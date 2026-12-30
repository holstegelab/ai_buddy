"""Flag clear conflicts with the three supported calculations. Never derive settings from prose."""

import re

from .pilot import DepthRequest


# Words that never change what a supported calculation does. Anything else in a
# question is reported back, because a list of unsupported conditions is never
# complete. Leave out words such as "not", "without", "exclude" and "both".
_COMMON = """
a about across again an analysis and any are as at be by calculate can change compute could count counts
counting do does each every file find for from genetic get give have help how i if in instead is it jobs
know many me multi my need now number of on or our per please position positions record records report row
rows run s sample samples script show site sites submit summarize summary table tell that the then there
this to tsv us variant variants vcf want we what where which whole with within would you your
"""
_WORDS = {
    "low-depth": """
        below calls check coverage covered cut cutoff denominator depth depths divide divided
        dividing dp fall fewer format fraction gives had has individuals less loci locus low lower
        numerator percent percentage percentages poorly proportion read reads return sequencing
        should strictly than threshold treat treating under use using value values when""",
    "carriers": """
        allele alleles alternate alt calls carrier carriers carry carrying distinct diploid genotype
        genotypes gt individuals once people persons phased subjects table together unphased""",
    "cohort-af": """
        af all allele alleles allelic alternate alt between case cases cohort cohorts column compare
        compared comparing association comparison control controls depth differ difference differences
        different dp exact fisher format frequencies frequency group groups has header headers id ids
        manifest manifests missingness odds p pairwise pvalue pvalues ratio ratios snp snps test two using
        value values versus vs""",
}
# Phrases describing a choice are removed only if the calculation applies that
# choice. Otherwise words such as "missing" or a stray number are reported back.
_THING = (r"(?:(?:low|poorly|covered|coverage|depth|dp)[ -])*(?:samples?|individuals?|people|persons?|sites?|variants?"
          r"|positions?|records?|rows?|loci|locus|snps?|genotypes?|calls?)\b")
_END = (r"(?!\d|[.,]\d)(?!(?: ?x\b| reads?\b)?\s*(?:%|percent|of\b|or\b|and (?:below|under|above)|" + _THING + r"))"
        r"(?: ?x\b| reads?\b)?")
_DP = r"(?: (?:format/)?(?:dp|depths?|data|values?|samples?|genotypes?|calls?|gts?))*"
_GT = r"(?: (?:data|values?|genotypes?|calls?|gts?))*"


def _depth_phrases(request: DepthRequest, empty: str | None) -> list[str]:
    missing, whole = rf"(?:the |any |samples with )?missing{_DP}", r"\b(?:all|no) (?:the )?(?:dp|depths?|samples?|values?)"
    alone = rf"(?:the |any )?missing\b(?!{_DP} (?:from|in) ){_DP}"
    count = r" (?:from|in) (?:the |my )?(?:numerator|count)\b"
    base = r"(?: (?:from|in) (?:the |my )?denominator)?\b"
    equals = r" (?:is|are|as|gives?|should be|counts? as|means?) "
    phrases = [r"(?:\b(?:below|under|(?:less|fewer|lower) than)|<|\b(?:threshold|cut[ -]?off)(?: of| is| ?[=:])?) ?"
               + str(request.threshold) + _END]
    # What to report when every depth is missing. Name the row before single missing values.
    result = empty or ("zero" if request.missing == "ignore" else "low")
    word = {"zero": r"(?:zero|0(?:\.00)?%?)", "NA": r"na\b", "low": r"(?:low|100%?)"}.get(result)
    when = (rf"(?: (?:when|if|where) (?:{whole} (?:is|are|have) (?:missing|reported)|all missing)"
            r"| for (?:the )?empty (?:rows?|sites?|records?))")
    if result == "skip":
        phrases.append(rf"\bskip(?:ping)? (?:the )?(?:empty )?(?:rows?|sites?|records?){when}?")
    else:
        phrases += [rf"\b(?:report|return|use|give|show|mark)(?: as)? {word}{when}?",
                    rf"(?<!treat )(?<!treating )(?<!count )(?<!mark )\ball missing{_DP}{equals}{word}", word + when]
    if request.missing == "ignore":
        phrases += [rf"\b(?:exclud(?:e|ing)|omit(?:ting)?|ignor(?:e|ing)) {missing}{count}",
                    rf"\bignor(?:e|ing) {alone}",
                    rf"{missing} (?:is |are )?ignored\b(?! (?:from|in) )"]
    else:
        phrases.append(rf"(?:\b(?:treat|count|mark)(?:ing)? (?:all )?|(?<!all )){missing}{equals}(?:low|zero|0)\b")
    if request.denominator == "all":
        phrases += [rf"\binclud(?:e|ing) {missing} in (?:the |my )?denominator\b", r"\ball (?:the |my )?samples\b",
                    r"\bdenominator ?(?:of|is|=|should be)? ?all\b"]
    else:
        known = r"(?:observed|non-missing|reported)"
        phrases += [rf"\b(?:exclud(?:e|ing)|omit(?:ting)?|ignor(?:e|ing)|drop(?:ping)?|without) {missing}{base}",
                    rf"\b(?:exclud(?:e|ing)|omit(?:ting)?) samples without (?:reported )?(?:dp|depths?){base}",
                    rf"{missing} (?:is |are )?(?:excluded|ignored){base}",
                    rf"\b(?:only )?(?:samples (?:with|that have) )?(?:a )?{known}(?: (?:dp|depths?|samples?|values?))?"
                    r"(?: only)?\b", r"\b(?:only )?samples (?:with|that have) (?:a )?(?:dp|depth)\b(?: only)?"]
    return phrases


_CARRIER_PHRASES = [
    r"\b(?:heterozygous and homozygous|homozygous and heterozygous)\b",
    r"\bincluding (?:heterozygotes and homozygotes|homozygotes and heterozygotes)\b",
    r"\bhomozygotes count(?:ed)? once\b", r"\bat least one (?=alternate|alt)",
    r"\b(?:exclud(?:e|ing)|ignor(?:e|ing)|without) (?:the |any )?(?:missing (?:and|or) )?"
    rf"(?:missing|partial(?:ly missing)?){_GT}\b",
    rf"\bmissing{_GT} (?:is |are )?(?:ignored|excluded)\b"]


def _cohort_phrases(min_dp: int, sample_column: int, header: bool) -> list[str]:
    phrases = [r"\bboth (?:cohorts|groups)\b",
               rf"(?:\b(?:at least|min(?:imum)?(?: of)?)|>=|≥) ?{min_dp} ?(?:x|reads|dp|depth)\b",
               r"\b(?:min(?:imum)?[ -])?(?:dp|depth|reads)(?: (?:threshold|cut[ -]?off|filter))?"
               rf" ?(?:>=|≥|=|:|of at least|of|at least)? ?{min_dp}" + _END,
               rf"\bcolumn ?=? ?{sample_column}" + _END]
    if min_dp == 0:
        phrases.append(_NO_DP)
    if not header:
        phrases.append(r"\b(?:no|without(?: an?)?) (?:column )?headers?\b")
    return phrases


_SITE_DP = r"\b(?:info\s*[/.:]\s*dp|(?:site|record)[ -](?:level )?(?:depth|dp))\b"
_NO_DP = (r"\b(?:no|without(?: an?)?|disabled?|do not apply) (?:minimum |min )?"
          r"(?:depth|dp)[ -]filter(?:ing|s)?\b")


def _clean(question: str) -> str:
    text = " ".join(question.casefold().split())
    text = re.sub(r"\b(?:both )?(?:biallelic and multiallelic|multiallelic and biallelic)\b"
                  r"|\ball (?:variants|sites|positions|records|rows)\b|\b(?:per|each|every) snps?\b", "", text)
    return re.sub(r"\b(?:no|without(?: an?)?) (?:other |additional )?(?:sample subsets?|"
                  r"(?:pass|qual|gq)[ -]filter(?:ing|s)?|region filters?)\b", "", text)


def unused(task: str, question: str, *, applied=(), labels=()) -> list[str]:
    """List the words and numbers in a question that the calculation will not apply."""
    text = _clean(question)
    names = [re.sub(r"[_.-]", "[ _.-]", re.escape(label.casefold()).replace("\\", "")) for label in labels]
    for pattern in (*(rf"\b{name}\b" for name in names), *applied):
        text = re.sub(pattern, " ; ", text)
    known = {*_COMMON.split(), *_WORDS[task].split()}
    return list(dict.fromkeys(token for token in _tokens(text) if token not in known))


def unused_depth(question: str, request: DepthRequest, empty: str | None) -> list[str]:
    return unused("low-depth", question, applied=[_NO_DP, *_depth_phrases(request, empty)])


def unused_carriers(question: str) -> list[str]:
    return unused("carriers", question, applied=[_NO_DP, *_CARRIER_PHRASES])


def unused_cohort(question: str, min_dp: int, sample_column: int, header: bool, labels) -> list[str]:
    return unused("cohort-af", question, applied=_cohort_phrases(min_dp, sample_column, header), labels=labels)


def _tokens(text: str) -> list[str]:
    # A lone dot is how VCF writes a missing value.
    return re.findall(r"\d+(?:\.\d+)?|[^\W\d_]+|(?<=\s)\.(?=\s\w)", text)


def depth_conflict(question: str, request: DepthRequest) -> bool:
    text = _clean(question)
    other = (r"\bdenominator (?:\w+ ){0,2}(?:observed|reported)\b|\bsamples (?:with|that have) (?:a )?(?:dp|depth)\b"
             r"(?! ?(?:of|below|under|less|lower|fewer|<|=))" if request.denominator == "all" else
             r"\ball (?:the |my )?samples\b(?! (?:are|have) missing)|\bdenominator ?(?:of|is|=|should be)? ?all\b|\bdivid\w* by all\b"
             r"|\bdivid\w* by (?:the )?(?:total )?(?:number of )?samples\b(?! (?:with|that have))")
    return bool(
        re.search(_SITE_DP, text) or re.search(other, text)
        or re.search(r"\b(?:show|report|list)(?: the)? (?:dp|depths?)\b|\bhow many reads\b"
                     r"|\b(?:per|each|every)[ -](?:sample|individual|person)\b"
                     r"|\b(?:which|list|show|identify)(?: the)? samples\b|\bsites where\b"
                     r"(?! (?:all|no) (?:the )?(?:dp|depths?|samples?) (?:is|are|have) (?:missing|reported))"
                     r"|\b(?:how many|number of|count) (?:sites|variants|records|positions|loci)\b"
                     r"|\b(?:percent(?:ages?)?|proportion|fraction) of (?:sites|variants|records|positions)\b"
                     r"|\b(?:percent(?:ages?)?|proportion|fraction) (?:below|under|less than|<)", text)
        or re.search(r"<\s*=|=\s*<|≤|>|≥|\b(?:or less|or fewer|or lower|or below|not (?:below|under|less|fewer|lower))\b",
                     text))


def carrier_conflict(question: str) -> bool:
    return bool(re.search(r"\b(?:(?:per|each|every)[ -](?:sample|individual|person|genotype)"
                          r"|(?:which|list|show)(?: the)? (?:samples|individuals|people|carriers)"
                          r"|count(?:ing)? (?:missing|partial)|count alternate alleles"
                          r"|across all (?:variants|sites))\b", " ".join(question.casefold().split())))


def cohort_conflict(question: str, min_dp: int, sample_column: int, header: bool) -> bool:
    text = _clean(question)
    if (re.search(_SITE_DP, text)
            or re.search(r"\b(?:(?:cases|controls) only|only (?:cases|controls)|(?:per|each|every)[ -]sample"
                         r"|(?:compar\w*|test\w*) missingness|alt(?:ernate)? (?:reads|dp|depth)|allel(?:e|ic) (?:dp|depth))\b", text)):
        return True
    if re.search(_NO_DP, text) and min_dp != 0:
        return True
    if header and re.search(r"\b(?:no (?:column )?headers?|without (?:a |column )?headers?|headerless)\b", text):
        return True
    if not header and re.search(r"\b(?:with|has|have) (?:a )?(?:column )?headers?\b", text):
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
