"""Flag clear conflicts with the three supported calculations. Never derive settings from prose."""

import re

from .pilot import DepthRequest


# Words that never change what a supported calculation does. Anything else in a
# question is reported back, because a list of unsupported conditions is never
# complete. Leave out words such as "not", "without", "exclude" and "both".
_COMMON = """
a about across again an analysis and any are as at be by calculate can change compute could count counts counting do
does each every file find for from genetic get give have help how i if in instead is it jobs know many me multi my need now
number of on or our per please position positions record records report row rows run s sample samples script show site
sites submit summarize summary table tell that the then there this to tsv us variant variants vcf want we what where
which whole with within would you your
"""
_WORDS = {
    "low-depth": """
        all below calls check coverage covered cut cutoff denominator depth depths divide divided dividing dp empty
        fewer format fraction gives had individuals less locus loci low lower na numerator only percent percentage
        percentages poorly proportion read reads reported return sequencing should strictly than threshold treat treating
        under use using value values when""",
    "carriers": """
        allele alleles alternate alt calls carrier carriers carry carrying distinct diploid genotype
        genotypes gt individuals once people persons phased subjects table together unphased""",
    "cohort-af": """
        af all allele alleles allelic alternate alt between case cases cohort cohorts column compare
        comparing association comparison control controls depth differ difference differences different dp exact fisher format frequencies frequency group
        groups has header headers id ids manifest manifests missingness odds p pvalue pvalues ratio
        ratios snp snps test two using value values versus vs""",
}
# Phrases that describe a choice the calculation does apply. Contradictory
# choices are found first by the conflict checks below. A number or a word such
# as "missing" outside these phrases is reported back.
_END = r"(?![\d.]*\d)(?!\s*(?:%|percent|of|samples?|sites?|variants?|positions?|or|and (?:below|under|above)))"
_MISSING = r"(?:the |all )?missing(?: (?:format/)?(?:dp|depths?|data|values?|genotypes?|calls?|gts?|samples?))?"
_APPLIED = {
    "low-depth": (
        r"(?:below|under|(?:less|fewer|lower) than|<|threshold(?: of| is| =)?|cut[ -]?off(?: of| is| =)?)"
        r" ?{threshold}(?: ?x\b| reads?\b)?" + _END,
        r"\b(?:exclud(?:e|ing)|omit(?:ting)?|drop(?:ping)?) samples with(?: missing|out)(?: (?:dp|depths?|values?))?\b",
        r"\binclud(?:e|ing) (?:samples with )?" + _MISSING + r" (?:in|in the|in my) denominator\b",
        r"\b(?:ignor(?:e|ing)|exclud(?:e|ing)|omit(?:ting)?|drop(?:ping)?|skip(?:ping)?"
        r"|treat(?:ing)?|mark(?:ing)?) " + _MISSING + r"\b(?: (?:as|is) (?:low|zero|0)\b)?",
        _MISSING + r" (?:is |are )?(?:ignored|excluded)\b",
        r"\b(?:all )?missing(?: (?:dp|depths?|values?))? (?:is|are|as|gives?|should be) (?:low|zero|0|na)\b",
        r"\b(?:when|if|where) (?:all|no) (?:dp|depths?|values?) (?:is|are) (?:missing|reported)\b",
        r"\b(?:report|return|use) (?:zero|0)\b",
        r"\bskip (?:the )?(?:empty )?(?:rows?|sites?)\b",
        r"\b(?:observed|non-missing)\b"),
    "carriers": (r"\b(?:heterozygous and homozygous|homozygous and heterozygous)\b",
                 r"\bincluding (?:heterozygotes and homozygotes|homozygotes and heterozygotes)\b",
                 r"\bhomozygotes count(?:ed)? once\b", r"\bat least one (?=alternate|alt)",
                 r"\b(?:exclud(?:e|ing)|ignor(?:e|ing)|without) " + _MISSING + r"\b",
                 _MISSING + r" (?:is |are )?(?:ignored|excluded)\b",
                 r"\b(?:exclud(?:e|ing)|ignor(?:e|ing)|without) (?:missing (?:and|or) )?partial(?:ly missing)?"
                 r" (?:genotypes?|calls?|gts?)\b"),
    "cohort-af": (
        r"\bboth cohorts\b",
        r"\b(?:at least|min(?:imum)?(?: of)?|>=|≥) ?{min_dp} (?:reads|dp|depth)\b",
        r"(?:\bat least|>=|≥) ?{min_dp} (?:reads|dp|depth)\b",
        r"\b(?:min(?:imum)?[ -])?(?:dp|depth|reads)(?: (?:threshold|cut[ -]?off|filter))?"
        r" ?(?:>=|≥|=|:|of at least|of|at least)? ?{min_dp}(?: reads\b)?" + _END,
        r"\bcolumn ?=? ?{sample_column}\b" + _END,
        r"\b(?:no|without(?: an?)?) (?:column )?headers?\b",
        r"\bmin(?:imum)? (?:dp|depth)\b(?= (?:threshold|cut))"),
}
_SITE_DP = r"\b(?:info\s*[/.:]\s*dp|(?:site|record)[ -](?:level )?(?:depth|dp))\b"
_NO_DP = (r"\b(?:no|without(?: an?)?|disabled?|do not apply) (?:minimum |min )?"
          r"(?:depth|dp)[ -]filter(?:ing|s)?\b")


def _clean(question: str) -> str:
    text = " ".join(question.casefold().split())
    text = re.sub(r"\b(?:both )?(?:biallelic and multiallelic|multiallelic and biallelic)\b"
                  r"|\ball (?:variants|sites|positions|records|rows)\b|\b(?:per|each|every) snps?\b", "", text)
    return re.sub(r"\b(?:no|without(?: an?)?) (?:other |additional )?(?:sample subsets?|"
                  r"(?:pass|qual|gq)[ -]filter(?:ing|s)?|region filters?)\b", "", text)


def unused(task: str, question: str, *, numbers=None, labels=()) -> list[str]:
    """List the words and numbers in a question that the calculation will not apply."""
    text = re.sub(_NO_DP, " ", _clean(question))
    for pattern in _APPLIED[task]:
        for name, value in (numbers or {}).items():
            pattern = pattern.replace("{" + name + "}", rf"{value}(?!\d)")
        text = re.sub(pattern, " ", text)
    known = {*_COMMON.split(), *_WORDS[task].split()}
    for label in labels:
        known.update(_tokens(label.casefold()))
    return list(dict.fromkeys(token for token in _tokens(text) if token not in known))


def _tokens(text: str) -> list[str]:
    return re.findall(r"\d+(?:\.\d+)?|[^\W\d_]+", text)


def depth_conflict(question: str, request: DepthRequest, empty: str | None) -> bool:
    text = _clean(question)
    if (re.search(_SITE_DP, text) or re.search(r"\b(?:show|report|list)(?: the)? (?:dp|depths?)\b", text)
            or re.search(r"\b(?:(?:per|each|every)[ -](?:sample|individual|person)"
                         r"|(?:which|list|show|identify)(?: the)? samples|sites where)\b", text)
            or re.search(r"<\s*=|=\s*<|≤|>|≥|\b(?:or less|or fewer|or lower|or below|not (?:below|under|less|fewer|lower))\b",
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
                r"|\bdenominator (?:of |is )?(?:observed|non-missing|reported)\b"
                r"|\b(?:observed|non-missing|reported) (?:samples )?as (?:the |a )?denominator\b"
                r"|\b(?:of|by) (?:the )?(?:observed|non-missing|reported)\b"
                r"|\bdivid\w* by (?:the )?(?:number of )?samples (?:with|that have) (?:dp|depth)\b")
    all_samples = (r"\ball samples\b|\binclud(?:e|ing) missing(?: dp| depths?| values?)? "
                   r"(?:in|in the|in my) denominator\b|\bdenominator (?:of |is )?all\b"
                   r"|\bdivid\w* by all\b")
    if re.search(observed if request.denominator == "all" else all_samples, text):
        return True
    if request.missing == "ignore" and re.search(
            r"\bmissing(?: dp| depths?| values?)? (?:as|is|are|(?<!all missing )should be|counts? as) "
            r"(?:low|zero|0|under|below)\b", text):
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
    return bool(re.search(r"\b(?:(?:per|each|every)[ -](?:sample|individual|person|genotype)"
                          r"|(?:which|list|show)(?: the)? (?:samples|individuals|people|carriers)"
                          r"|count(?:ing)? (?:missing|partial)|count alternate alleles)\b", _clean(question)))


def cohort_conflict(question: str, min_dp: int, sample_column: int, header: bool) -> bool:
    text = _clean(question)
    if (re.search(_SITE_DP, text)
            or re.search(r"\b(?:(?:cases|controls) only|only (?:cases|controls)|(?:per|each|every)[ -]sample"
                         r"|alt(?:ernate)? reads|allel(?:e|ic) depth)\b", text)):
        return True
    if re.search(_NO_DP, text) and min_dp != 0:
        return True
    if header and re.search(r"\b(?:no (?:column )?headers?|without (?:a |column )?headers?|headerless)\b", text):
        return True
    if not header and re.search(r"\b(?:with|has|have) (?:a )?headers?\b", text):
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
