"""Recalculate the six expected tables from the input files, and show what common mistakes would give.

Standard library only. Written separately from the hand-made expected.tsv files.
Usage: python verify.py            compare every table
       python verify.py --mistakes also list the wrong tables
"""
from fractions import Fraction
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent.parent


def records(path):
    names = []
    for line in path.read_text().splitlines():
        if line.startswith("##"):
            continue
        cells = line.split("\t")
        if line.startswith("#CHROM"):
            names = cells[9:]
            continue
        keys = cells[8].split(":") if len(cells) > 8 else []
        calls = {n: dict(zip(keys, c.split(":"))) for n, c in zip(names, cells[9:])}
        yield dict(chrom=cells[0], pos=int(cells[1]), ref=cells[3], alts=cells[4].split(","), filter=cells[6],
                   calls=calls, raw=cells[9:])


def alleles(call):
    return re.split(r"[/|]", call.get("GT", "."))


def share(top, bottom, scale=100, digits=2):
    return f"{float(Fraction(top * scale, bottom)):.{digits}f}" if bottom else "NA"


def q1(folder, mistake=None):
    called, het = {}, {}
    total = 0
    for r in records(folder / "input.vcf"):
        if mistake == "only PASS records" and r["filter"] != "PASS":
            continue
        total += 1
        for name, call in r["calls"].items():
            gt = alleles(call)
            called.setdefault(name, 0), het.setdefault(name, 0)
            if mistake == "phased calls skipped" and "|" in call["GT"]:
                continue
            if "." in gt and not (mistake == "partial calls kept" and set(gt) != {"."}):
                continue
            called[name] += 1
            het[name] += len(set(gt)) > 1 and not (mistake == "1/2 not heterozygous" and "0" not in gt)
    if mistake == "all records in denominator":
        called = dict.fromkeys(called, total)
    return ["sample called_genotypes het_genotypes het_percent"] + [
        f"{n} {called[n]} {het[n]} {share(het[n], called[n])}" for n in called]


def q2(folder, mistake=None):
    ts = tv = 0
    for r in records(folder / "input.vcf"):
        if r["filter"] != "PASS" and mistake != "all FILTER values" and not (
                mistake == "FILTER . counted as PASS" and r["filter"] == "."):
            continue
        alts = r["alts"][:1] if mistake == "only the first ALT" else r["alts"]
        if mistake == "multiallelic records skipped" and len(alts) > 1:
            continue
        for alt in alts:
            if len(r["ref"]) != 1 or alt not in "ACGT":
                if not (mistake == "* counted as a base" and alt == "*"):
                    continue
            if {r["ref"], alt} in ({"A", "G"}, {"C", "T"}):
                ts += 1
            else:
                tv += 1
    return ["transitions transversions ts_tv_ratio", f"{ts} {tv} {share(ts, tv, 1)}"]


def q3(folder, mistake=None):
    out = ["chrom pos ref alt usable_samples usable_percent"]
    for r in records(folder / "input.vcf"):
        good = seen = 0
        for call, raw in zip(r["calls"].values(), r["raw"]):
            if mistake == "fixed field order GT:DP:GQ":
                call = dict(zip(("GT", "DP", "GQ"), raw.split(":")))
            if "." in alleles(call) and not (mistake == "partial calls kept" and set(alleles(call)) != {"."}):
                continue
            seen += 1
            dp, gq = (int(call[k]) if re.fullmatch(r"\d+", call.get(k, ".")) else None for k in ("DP", "GQ"))
            if mistake == "missing GQ or DP passes":
                dp, gq = 999 if dp is None else dp, 999 if gq is None else gq
            if dp is None or gq is None:
                continue
            good += dp > 10 and gq > 20 if mistake == "strictly above 10 and 20" else dp >= 10 and gq >= 20
        base = seen if mistake == "only called samples in denominator" else len(r["calls"])
        out.append(f"{r['chrom']} {r['pos']} {r['ref']} {','.join(r['alts'])} {good} {share(good, base)}")
    return out


def q4(folder, mistake=None):
    n, bad = {}, {}
    low, high = Fraction(1, 4), Fraction(3, 4)
    for r in records(folder / "input.vcf"):
        for name, call in r["calls"].items():
            n.setdefault(name, 0), bad.setdefault(name, 0)
            gt = alleles(call)
            if "." in gt or len(set(gt)) != 2 or ("0" not in gt and mistake != "1/2 included"):
                continue
            ad = call.get("AD", ".").split(",")
            if "." in ad:
                continue
            ad = [int(x) for x in ad]
            alt = 1 if mistake == "always the first ALT count" else max(int(g) for g in gt)
            total = ad[0] + ad[alt]
            if not total:
                n[name] += mistake == "zero reads kept as skewed"
                bad[name] += mistake == "zero reads kept as skewed"
                continue
            f = Fraction(ad[alt], total)
            n[name] += 1
            inside = low < f < high if mistake == "limits exclusive" else low <= f <= high
            bad[name] += f < low if mistake == "only low side checked" else not inside
    return ["sample evaluated_het_calls skewed_calls skewed_percent"] + [
        f"{s} {n[s]} {bad[s]} {share(bad[s], n[s])}" for s in n]


def q5(folder, mistake=None):
    out = ["chrom region_start region_end region variant_records"]
    variants = list(records(folder / "input.vcf"))
    for line in (folder / "regions.bed").read_text().splitlines():
        chrom, start, end, name = line.split("\t")
        start, end, count = int(start), int(end), 0
        bases = set(range(start + 1, end + 1))  # BED to 1-based positions
        if mistake == "BED read as 1-based, both ends in":
            bases = set(range(start, end + 1))
        if mistake == "VCF position not shifted":
            bases = set(range(start, end))
        for v in variants:
            span = range(v["pos"], v["pos"] + (1 if mistake == "only POS tested" else len(v["ref"])))
            count += v["chrom"] == chrom and bool(bases & set(span))
        if count or mistake != "empty regions left out":
            out.append(f"{chrom} {start} {end} {name} {count}")
    return out


def q6(folder, mistake=None):
    sex = dict(l.split("\t") for l in (folder / "sex.tsv").read_text().splitlines()[1:])
    par = [(10001, 2781479), (155701383, 156030895)]  # GRCh38, 1-based, both ends included
    out = ["chrom pos ref alt alt_copies called_copies alt_frequency"]
    for r in records(folder / "input.vcf"):
        if r["chrom"] != "chrX" or mistake != "PAR kept" and any(a <= r["pos"] <= b for a, b in par):
            continue
        copies = []
        for name, call in r["calls"].items():
            gt = alleles(call)
            if "." in gt:
                continue
            if sex[name] == "male" and mistake != "males counted as written":
                if len(set(gt)) > 1:
                    if mistake != "heterozygous males kept":
                        continue
                else:
                    gt = gt[:1]
            copies += gt
        for i, alt in enumerate(r["alts"], 1):
            k = copies.count(str(i))
            out.append(f"{r['chrom']} {r['pos']} {r['ref']} {alt} {k} {len(copies)} {share(k, len(copies), 1, 4)}")
    return out


MISTAKES = {
    q1: ["1/2 not heterozygous", "partial calls kept", "phased calls skipped", "all records in denominator",
         "only PASS records"],
    q2: ["all FILTER values", "FILTER . counted as PASS", "only the first ALT", "multiallelic records skipped",
         "* counted as a base"],
    q3: ["fixed field order GT:DP:GQ", "strictly above 10 and 20", "missing GQ or DP passes",
         "only called samples in denominator", "partial calls kept"],
    q4: ["always the first ALT count", "limits exclusive", "1/2 included", "zero reads kept as skewed",
         "only low side checked"],
    q5: ["BED read as 1-based, both ends in", "VCF position not shifted", "only POS tested",
         "empty regions left out"],
    q6: ["males counted as written", "heterozygous males kept", "PAR kept"],
}

if __name__ == "__main__":
    failed = 0
    for function, mistakes in MISTAKES.items():
        folder = next(HERE.glob(function.__name__.upper() + "_*"))
        expected = [l.replace("\t", " ") for l in (folder / "expected.tsv").read_text().splitlines()]
        same = function(folder) == expected
        failed += not same
        print(f"{folder.name}: {'agrees' if same else 'DIFFERS'}")
        seen = []
        for mistake in mistakes:
            wrong = function(folder, mistake)
            if wrong == expected or wrong in seen:
                print(f"  NOT DISTINGUISHED: {mistake}")
                failed += 1
            seen.append(wrong)
            if "--mistakes" in sys.argv:
                print(f"  if {mistake}:", *[l for l in wrong[1:] if l not in expected]
                      or [f"{len(wrong) - 1} rows"], sep="\n      ")
    sys.exit(bool(failed))
