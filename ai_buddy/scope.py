"""Flag clear conflicts with the three supported calculations. Never derive settings from prose."""

import re

from .pilot import DepthRequest


_SUBSET = (r"\b(cases?|controls?|groups?|cohorts?|subsets?|manifest|ancestry|"
           r"males?|females?|affected|unaffected|unrelated|proband[s]?|selected samples|"
           r"sample list|per[ -](sample|individual|person))\b")
_FILTERS = (r"\bfilter\s*=|\b(bed|regions?|chromosomes?|chr(?:\d+|x|y|m)|gq|qual|pass|passing|"
            r"biallelic|(?:snps?|snvs?|indels?)[ -]only|only (?:snps?|snvs?|indels?)|"
            r"adjusted|regression|covariates?)\b")
_SITE_DP = r"\b(?:info\s*[/.:]\s*dp|(?:site|record)[ -](?:level )?(?:depth|dp))\b"
_NO_DP = (r"\b(?:no|without(?: an?)?|disabled?|do not apply) (?:minimum |min )?"
          r"(?:depth|dp)[ -]filter(?:ing|s)?\b")


def _clean(question: str) -> str:
    text = " ".join(question.casefold().split())
    text = re.sub(r"\b(?:biallelic and multiallelic|multiallelic and biallelic)\b", "", text)
    return re.sub(r"\b(?:no|without(?: an?)?) (?:other |additional )?(?:sample subsets?|"
                  r"(?:pass|qual|gq)[ -]filter(?:ing|s)?|region filters?)\b", "", text)


def depth_conflict(question: str, request: DepthRequest, empty: str | None) -> bool:
    text = _clean(question)
    if (re.search(_SUBSET, text) or re.search(_FILTERS, text) or re.search(_SITE_DP, text)
            or re.search(r"\b(carriers?|per[ -]allele|mean|median|average|genotyped samples|"
                         r"called genotypes?|complete (?:gt|genotypes?))\b", text)
            or re.search(r"<\s*=|≤|>|≥|\b(at most|or less|or fewer|or lower|above|greater than|at or below|"
                         r"less than or equal|up to|at least)\b", text)):
        return True
    for cutoff in re.findall(r"(?:<|below\b|under\b|less than\b|(?:threshold|cut[ -]?off)\b\s*(?:of|=|:)?)"
                             r"\s*(\d+(?:\.\d+)?)", text):
        if cutoff.lstrip("0") != str(request.threshold):
            return True
    return _missing_conflict(text, request, empty)


def _missing_conflict(text: str, request: DepthRequest, empty: str | None) -> bool:
    # Keeping missing samples out of the numerator and out of the denominator
    # are independent choices. Normalize the object of "exclude" or "include".
    text = re.sub(r"\bsamples with missing\b", "missing", text)
    text = re.sub(r"\bsamples without (?:reported )?(dp|depth)\b", r"missing \1", text)
    # "All missing is zero" describes the row. "Treat all missing DP as
    # zero" changes each missing sample, even in a partially observed row.
    text = re.sub(r"\ball missing is\b", "all missing should be", text)
    observed = (r"\bignor(?:e|ing) missing(?: dp| depths?| values?)? (?:from|in) (?:the )?denominator\b"
                r"|\b(?:exclud(?:e|ing)|omit(?:ting)?|without|drop(?:ping)?) (?:the )?missing\b"
                r"(?! (?:dp |depths? |values? )?(?:from |in )(?:the )?(?:numerator|count))"
                r"|\bonly (?:reported|observed|non-missing|samples with (?:reported|observed|non-missing))\b"
                r"|\b(?:reported|observed|non-missing) (?:dp|depths?|samples?) only\b"
                r"|\bdenominator (?:of |is )?(?:observed|non-missing|reported)\b")
    all_samples = (r"\ball samples\b|\binclud(?:e|ing) missing(?: dp| depths?| values?)? "
                   r"(?:in|in the|in my) denominator\b|\bdenominator (?:of |is )?all\b")
    if re.search(observed if request.denominator == "all" else all_samples, text):
        return True
    if request.missing == "ignore" and re.search(
            r"\bmissing(?: dp| depths?| values?)? (?:as|is|are) (?:low|zero|0)\b", text):
        return True
    if request.missing == "low" and re.search(r"\b(?:ignor(?:e|ing)|exclud(?:e|ing)) missing\b", text):
        return True
    expected = empty or ("zero" if request.missing == "ignore" else "low")
    action = r"\b(?:report|return|use|all missing (?:should be|gives?)) "
    for policy, pattern in (("skip", r"\bskip\b"), ("zero", action + r"(?:zero|0)\b"), ("NA", action + r"na\b")):
        if re.search(pattern, text) and policy != expected:
            return True
    return False


def carrier_conflict(question: str) -> bool:
    text = re.sub(_NO_DP, "", _clean(question))
    return bool(re.search(_SUBSET, text) or re.search(_FILTERS, text) or re.search(
        r"\b(haploid|polyploid|triploid|copies|dosage|frequenc(?:y|ies)|percentages?|proportions?|"
        r"dp|depth|bcf|gz|(?:includ(?:e|ing)|count(?:ing)?|keep(?:ing)?) (?:missing|partial(?:ly)?|incomplete)|"
        r"only (?:if|when) (?:gt|genotype) is (?:missing|partial|incomplete)|"
        r"(?:heterozyg\w*|homozyg\w*|phased|unphased) only|"
        r"only (?:heterozyg\w*|homozyg\w*|phased|unphased))\b", text))


def cohort_conflict(question: str, min_dp: int, sample_column: int, header: bool) -> bool:
    text = _clean(question)
    if (re.search(_FILTERS, text) or re.search(_SITE_DP, text)
            or re.search(r"\b(carriers?|indels?|manhattan|plots?|cases only|controls only|per[ -]sample)\b", text)):
        return True
    if re.search(_NO_DP, text) and min_dp != 0:
        return True
    if header and re.search(r"\b(?:no header|without (?:a )?header|headerless)\b", text):
        return True
    if not header and re.search(r"\b(?:with|has|have) (?:a )?header\b", text):
        return True
    for column in re.findall(r"\b(?:sample(?: id)? )?column\s*=?\s*(\d+)", text):
        if column.lstrip("0") != str(sample_column):
            return True
    # The pinned filter is inclusive. A strict comparison has different semantics.
    if re.search(r"\b(?:dp|depth)\s*(?:>(?!=)|<|≤|above|below|greater than|less than)", text):
        return True
    cutoffs = re.findall(r"\b(?:min(?:imum)?[ -]?)?(?:dp|depth)(?: (?:threshold|cut[ -]?off))?\s*"
                         r"(?:>=|≥|=|:|of|at least)?"
                         r"\s*(\d+(?:\.\d+)?)", text)
    cutoffs += re.findall(r"(?:at least|>=|≥)\s*(\d+(?:\.\d+)?)\s*(?:reads|dp|depth)\b", text)
    return any((value.lstrip("0") or "0") != str(min_dp) for value in cutoffs)
