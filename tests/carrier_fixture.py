"""Invented Messages response. Never install this fixture or run it outside review."""

from difflib import unified_diff


SOURCE = r'''"""Report per-ALT sample carrier counts from a plain diploid VCF."""

import argparse
import os
from pathlib import Path
import subprocess
import tempfile


def summarize(lines, out):
    out.write("CHROM\tPOS\tREF\tALT\tcarriers\n")
    for line in lines:
        chrom, pos, ref, alt, *genotypes = line.rstrip("\n").split("\t")
        if not genotypes:
            raise ValueError("Expected genotype columns")
        if alt == ".":
            continue
        alts = alt.split(",")
        counts = [0] * len(alts)
        for genotype in genotypes:
            gt = genotype.replace("|", "/").split("/")
            if "." in gt:
                continue
            if len(gt) != 2:
                raise ValueError("Expected diploid genotypes")
            for allele in set(map(int, gt)):
                if not 0 <= allele <= len(alts):
                    raise ValueError("Genotype allele outside ALT list")
                if allele:
                    counts[allele - 1] += 1
        for base, count in zip(alts, counts):
            out.write(f"{chrom}\t{pos}\t{ref}\t{base}\t{count}\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vcf", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not args.vcf.is_file() or args.vcf.suffix != ".vcf":
        parser.error("Provide a plain .vcf file")
    if os.path.lexists(args.output):
        parser.error("Output already exists")
    command = ["bcftools", "query", "-f", r"%CHROM\t%POS\t%REF\t%ALT[\t%GT]\n",
               str(args.vcf.absolute())]
    try:
        with tempfile.NamedTemporaryFile("w", dir=args.output.parent, encoding="utf-8") as out:
            with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as records:
                with records.stdout:
                    summarize(records.stdout, out)
                if records.wait():
                    raise ValueError("bcftools could not read VCF genotypes")
            out.flush()
            os.link(out.name, args.output)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
'''


def carrier_patch(*, wrong=False):
    code = SOURCE.replace("set(map(int, gt))", "map(int, gt)") if wrong else SOURCE
    return "".join(unified_diff([], code.splitlines(True), fromfile="/dev/null",
                                tofile="b/carrier_counts.py"))
