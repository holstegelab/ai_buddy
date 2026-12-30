"""Flag clear conflicts with the three supported calculations. Never derive settings from prose."""

import re

from .pilot import DepthRequest


# Words that a supported calculation already covers. Anything else in a question
# is reported back, because a list of unsupported conditions is never complete.
_COMMON = """
a about an and any are as at be by calculate can change compute could count counts counting do does each every file
find for from genetic get give have how i if in instead is it list many me my need now number of on or our per please
position positions record records report row rows run sample samples show site sites submit jobs table tell
that the then there this to tsv us variant variants vcf want we what where which whole with within would you your
"""
_WORDS = {
    "low-depth": """
        all below coverage covered cut cutoff denominator depth depths divide divided dividing dp drop dropping
        empty exclude excluding fewer format fraction had ignore ignoring include including less locus loci
        low lower mark missing na non not numerator observed off omit omitting only percent percentage
        percentages proportion read reads reported return should skip strictly than threshold treat treating
        under use using value values when without x zero""",
    "carriers": """
        allele alleles alternate alt both calls carrier carriers carry carrying distinct diploid exclude
        excluding genotype genotypes gt individuals missing partial people""",
    "cohort-af": """
        af allele alleles allelic alternate alt between case cases cohort cohorts column compare comparing
        comparison control controls cut cutoff depth dp exact filter filtering fisher format frequencies
        frequency group groups has header headers id ids least manifest manifests min minimum missingness odds
        off p pvalue pvalues ratio ratios reads threshold using value values versus vs without""",
}
_SITE_DP = r"\b(?:info\s*[/.:]\s*dp|(?:site|record)[ -](?:level )?(?:depth|dp))\b"
_NO_DP = (r"\b(?:no|without(?: an?)?|disabled?|do not apply) (?:minimum |min )?"
          r"(?:depth|dp)[ -]filter(?:ing|s)?\b")


def _clean(question: str) -> str:
    text = " ".join(question.casefold().split())
    text = re.sub(r"\b(?:biallelic and multiallelic|multiallelic and biallelic)\b", "", text)
    return re.sub(r"\b(?:no|without(?: an?)?) (?:other |additional )?(?:sample subsets?|"
                  r"(?:pass|qual|gq)[ -]filter(?:ing|s)?|region filters?)\b", "", text)


def unused(task: str, question: str, *, numbers=(), labels=()) -> list[str]:
    """List the words and numbers in a question that the calculation will not apply."""
    text = re.sub(_NO_DP, "", _clean(question))
    known = {*_COMMON.split(), *_WORDS[task].split(), *(str(number) for number in numbers)}
    for label in labels:
        known.update(_tokens(label.casefold()))
    return list(dict.fromkeys(token for token in _tokens(text) if token not in known))


def _tokens(text: str) -> list[str]:
    return re.findall(r"\d+(?:\.\d+)?|[^\W\d_]+", text)


def depth_conflict(question: str, request: DepthRequest, empty: str | None) -> bool:
    text = _clean(question)
    if (re.search(_SITE_DP, text) or re.search(r"\bper[ -](?:sample|individual|person)\b", text)
            or re.search(r"<\s*=|≤|>|≥|\b(?:or less|or fewer|or lower|or below|not (?:below|under|less|fewer|lower))\b",
                         text)):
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
    return bool(re.search(r"\bper[ -](?:sample|individual|person|genotype)\b", _clean(question)))


def cohort_conflict(question: str, min_dp: int, sample_column: int, header: bool) -> bool:
    text = _clean(question)
    if (re.search(_SITE_DP, text)
            or re.search(r"\b(?:(?:cases|controls) only|only (?:cases|controls)|per[ -]sample)\b", text)):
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
