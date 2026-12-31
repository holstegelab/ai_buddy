"""The agreed definition of a carrier count. SNPs_buddy has no script for it yet."""

EXAMPLE = ("Example: genotypes 0/1, 1/1, 1/2 and ./. give three carriers of allele 1 and one of allele 2. "
           "A homozygote counts once.")
PURPOSE = ("Plain multi-sample VCF, one row per record and alternate allele. Count distinct "
           "carriers once per ALT using complete diploid FORMAT/GT, phased or unphased. "
           "Exclude missing and partial genotypes. No other filters or sample subsets")
