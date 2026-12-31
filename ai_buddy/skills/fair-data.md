---
name: fair-data
source: written for ai_buddy from the FAIR principles, https://doi.org/10.1038/sdata.2016.18
license: same as ai_buddy
---

FAIR means findable, accessible, interoperable and reusable. It does not mean public. Cohort data stays restricted, and only its description can be shared.

- **Findable.** Choose a name, summary and keywords that a colleague would search for.
- **Accessible.** Describe the inputs well enough to request the same data. Never put sample names, people, paths or real values in a description or comment.
- **Interoperable.** Write a tidy table: one row per unit of analysis, one meaning per column, and never one column per sample. Columns for groups are fine when the request compares them. Use snake_case column names and NA for a missing value, never an empty cell, 0 or -1. Use standard terms and names, such as HGNC gene symbols, rsIDs, and VCF field names in lower case. Keep chromosome names as they are in the input. State the genome build, and for every position whether it is 0-based or 1-based.
- **Reusable.** Give every column a type, a unit and a meaning that says how it is calculated, including the denominator. Make every threshold a setting instead of a hidden number in the code. Explain the script and every option in its own help text. The same input and settings must always give the same table, in the same row order.

The files with checksums, versions and run times are written by a separate program. The script must not write them.
