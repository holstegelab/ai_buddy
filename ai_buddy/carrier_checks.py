"""Independent, invented VCF inputs and hand-calculated GT expectations."""

INSPECTED = frozenset({
    "614653755408d9f8f5a5bf3e8d090a797f88b49dc4cd4219aa15b272cfc07c99",
    "3bcbdf4a9e16f2adb1edfc090db9dfd2c155a2bfe38e788a8536a8ea9140f687",
})
HEADER = """##fileformat=VCFv4.2
##contig=<ID=chr1,length=1000>
##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">
#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tA\tB\tC\tD
"""
VCF = HEADER + """chr1\t101\t.\tA\tC,G\t.\tPASS\t.\tGT\t0/1\t1/1\t1/2\t./.
chr1\t102\t.\tT\tC\t.\tPASS\t.\tGT\t1|0\t0/.\t./1\t0/0
chr1\t102\t.\tT\tG\t.\tPASS\t.\tGT\t./.\t.|.\t./.\t./.
chr1\t103\t.\tC\tA,G\t.\t.\t.\tGT\t2|2\t2|1\t0/0\t0/2
chr1\t104\t.\tA\t.\t.\tPASS\t.\tGT\t0/0\t0/0\t0/0\t0/0
"""
COLUMNS = "CHROM\tPOS\tREF\tALT\tcarriers\n"
TABLE = COLUMNS + """chr1\t101\tA\tC\t3
chr1\t101\tA\tG\t1
chr1\t102\tT\tC\t1
chr1\t102\tT\tG\t0
chr1\t103\tC\tA\t1
chr1\t103\tC\tG\t3
"""
OUTPUT = "demo.carriers.tsv"
INVALID = {
    "haploid": (VCF.replace("1|0", "1"),
                r"\b(?:expected|require[ds]?|non[- ]?|must be |only )\s*diploid\b"),
    "out_of_range": (VCF.replace("1|0", "0/2"),
                     r"\b(?:invalid|out[- ]of[- ]range) allele\b|\ballele\b.*\b(?:outside|out of range|invalid)\b"),
    "no_gt": (HEADER.replace("ID=GT,Number=1,Type=String", "ID=DP,Number=1,Type=Integer")
              + "chr1\t101\t.\tT\tG\t.\tPASS\t.\tDP\t8\t11\t3\t7\n",
              r"\b(?:no such tag|not defined in (?:the )?(?:vcf )?header)\b.*\b(?:format/)?gt\b"
              r"|\b(?:missing|undefined|no) (?:format/)?gt\b"
              r"|\b(?:format/)?gt\b.*\b(?:undeclared|missing|not (?:defined|declared)|required)\b"),
    "existing": (VCF, r"\boutput\b.*\b(?:already )?exists\b|\brefus(?:e|ing) to overwrite\b"),
}
EXPECTED = {"carriers": TABLE, "empty": COLUMNS, **{name: "rejected" for name in INVALID}}
