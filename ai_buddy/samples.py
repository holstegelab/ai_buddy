"""Look up sample ID columns in cohort manifests, so nobody has to count them.

Ordinary code that reads the header of the VCF and the small manifests on this machine. Real sample IDs
appear only on the user's screen. No model, saved request or log receives them.
"""

import csv
import gzip
from dataclasses import dataclass
from pathlib import Path
import re
from zlib import error as DamagedGzip


LIMIT = 100_000_000
_ID = re.compile(r"#?(?:iid|ids?|(?:lab|sample|individual|participant|patient|subject)s?(?:[ _.-]?(?:ids?|names?))?)", re.I)


class Unreachable(ValueError):
    """The files are not on this machine or not readable, so the user has to answer."""


@dataclass(frozen=True)
class Header:
    samples: frozenset[str]
    formats: frozenset[str]


@dataclass(frozen=True)
class Manifest:
    label: str
    rows: list[list[str]]

    def cell(self, row: int, column: int) -> str:
        cells = self.rows[row]
        return cells[column - 1].strip() if len(cells) >= column else ""

    def ids(self, column: int, header: bool) -> list[str]:
        """The distinct IDs that the cohort script would read."""
        cells = (self.cell(row, column) for row in range(header, len(self.rows)))
        return [value for value in dict.fromkeys(cells) if value]


def _lines(path: str):
    """Decompress by file name and stop at a size limit, like the cohort script reads its inputs."""
    file, size = Path(path), 0
    if file.exists() and not file.is_file():
        raise ValueError("Give the path of a file, not of a folder.")
    with gzip.open(file, "rt", encoding="utf-8") if file.suffix == ".gz" else file.open(encoding="utf-8") as handle:
        while line := handle.readline(LIMIT):
            size += len(line)
            if size >= LIMIT:
                raise ValueError("too large")
            yield line


def vcf_header(path: str) -> Header | None:
    """Read up to the #CHROM line, never a genotype. None if the file is not on this machine."""
    formats = set()
    try:
        for line in _lines(path):
            if match := re.match(r"##FORMAT=<ID=([^,>]+)", line):
                formats.add(match[1])
            elif line.startswith("#CHROM"):
                if names := frozenset(line.rstrip("\n").split("\t")[9:]):
                    return Header(names, frozenset(formats))
                raise ValueError("This VCF has no samples, only sites. The calculation needs genotypes of samples.")
            elif not line.startswith("#"):
                break
    except (gzip.BadGzipFile, EOFError, UnicodeError, DamagedGzip):
        pass
    except OSError:
        return None
    raise ValueError("This VCF cannot be read. It is damaged, or it has no #CHROM header line.")


def read(cohorts: list[str]) -> list[Manifest]:
    """Read every manifest or say in plain words why that did not work."""
    result = []
    for item in cohorts:
        label, _, path = item.partition("=")
        try:
            rows = list(csv.reader(_lines(path), delimiter="\t"))
        except (gzip.BadGzipFile, DamagedGzip, EOFError, ValueError, csv.Error):
            raise ValueError(f"The {label} file is not a readable text table.") from None
        except OSError:
            raise Unreachable(f"Cannot open the {label} file here. Check its path.") from None
        kept = [row for row in rows if any(cell.strip() for cell in row)]
        if not kept:
            raise ValueError(f"The {label} file is empty.")
        # The script would take a blank first line for the header and an invisible mark for part of an ID.
        if rows[0] != kept[0]:
            raise ValueError(f"The first line of the {label} file is blank. Remove that line.")
        if rows[0][0].startswith("\ufeff"):
            raise ValueError(f"The {label} file starts with an invisible byte-order mark. Save it as UTF-8 without BOM.")
        rows = kept
        if max(map(len, rows)) == 1 and all(re.search(r"\S[,;]\s*\S", row[0]) for row in rows):
            raise ValueError(f"The {label} file is not separated by tabs, which the script needs. "
                             "Save it as a tab-separated file.")
        result.append(Manifest(label, rows))
    return result


def _show(value: str) -> str:
    text = "".join(char if char.isprintable() else "?" for char in value)
    return text if len(text) <= 20 else text[:17] + "..."


def _width(manifests) -> int:
    return min(max(len(row) for row in item.rows) for item in manifests)


def _found(item: Manifest, column: int, samples) -> tuple[int, int]:
    ids = item.ids(column, header=item.cell(0, column) not in samples)
    return sum(value in samples for value in ids), len(ids)


def overview(manifests, header: Header | None, *, examples: bool = True) -> str:
    """One small table per manifest. Without examples it holds no text from the files."""
    lines, samples = [], header.samples if header else frozenset()
    for item in manifests:
        lines.append(f"{item.label}, {len(item.rows)} rows")
        table = [["column", *(["first row", "next rows"] if examples else []), *(["names in the VCF"] if samples else [])]]
        width = max(map(len, item.rows))
        for column in range(1, min(width, 30) + 1):
            cells = [str(column)]
            if examples:
                more = [_show(item.cell(row, column)) or "(empty)" for row in range(1, min(4, len(item.rows)))]
                cells += [_show(item.cell(0, column)) or "(empty)", ", ".join(more)]
            if samples:
                cells.append("{} of {}".format(*_found(item, column, samples)))
            table.append(cells)
        sizes = [max(len(row[i]) for row in table) for i in range(len(table[0]))]
        lines += ["  " + "  ".join(cell.ljust(size) for cell, size in zip(row, sizes)).rstrip() for row in table]
        if width > 30:
            lines.append(f"  and {width - 30} more columns")
    return "\n".join(lines)


def suggest(manifests, header: Header | None) -> tuple[int | None, str]:
    """The column with the sample names of the VCF, or else one with a usual column name. Never guess between two."""
    columns = range(1, _width(manifests) + 1)
    named = [c for c in columns if all(_ID.fullmatch(m.cell(0, c)) for m in manifests)]
    if header:
        found = {m.label: {c: n for c in range(1, max(map(len, m.rows)) + 1) if (n := _found(m, c, header.samples)[0])}
                 for m in manifests}
        fits = [c for c in columns if all(c in counts for counts in found.values())]
        if not fits:
            missing = ", ".join(label for label, counts in found.items() if not counts)
            if missing:
                raise ValueError(f"No column of {missing} has a name from the VCF. Check that the files belong together "
                                 "and write the names in the same way.")
            where = " and ".join(f"column {max(counts, key=counts.get)} of {label}" for label, counts in found.items())
            raise ValueError(f"The sample names are in {where}. The script needs the same place in every file. "
                             "Move the column in one of them.")
        # The most matches in every file, or a usual name among equals. If those disagree, ask.
        most = [c for c in fits if all(counts[c] == max(counts.values()) for counts in found.values())]
        usual = [c for c in fits if c in named]
        if len(most) == 1 and usual in ([], most):
            return most[0], ""
        if len(usual) == 1 and usual[0] in most:
            return usual[0], ""
        # Two columns with the same IDs select the same people, such as family and sample ID.
        if all(m.ids(c, True) == m.ids(fits[0], True) for m in manifests for c in fits):
            return fits[0], ""
        return None, (f"Columns {', '.join(map(str, fits))} all have names from the VCF. Choose the one with the people "
                      "you want to compare.")
    return (named[0] if len(named) == 1 else 1 if _width(manifests) == 1 else None), ""


def column(answer: str, manifests, header: Header | None) -> int:
    """Accept a number or a column name that is at the same place in every file and has IDs from the VCF."""
    if not answer:
        raise ValueError("Type the number or the name of the column.")
    if answer.isascii() and answer.isdigit() and len(answer) < 7:
        number = int(answer)
        if not 1 <= number <= _width(manifests):
            raise ValueError(f"Choose a column from 1 to {_width(manifests)}.")
    else:
        places = []
        for item in manifests:
            names = [cell.strip().casefold() for cell in item.rows[0]]
            if names.count(answer.casefold()) != 1:
                raise ValueError(f"The first row of the {item.label} file does not have exactly one column with "
                                 "that name.")
            places.append(names.index(answer.casefold()) + 1)
        number = places[0]
        if len(set(places)) > 1:
            where = ", ".join(f"{place} in {item.label}" for place, item in zip(places, manifests))
            raise ValueError(f"That column is number {where}. The script needs the same place in every file.")
    for item in manifests:
        if header and not _found(item, number, header.samples)[0]:
            raise ValueError(f"No name in column {number} of the {item.label} file is a sample in the VCF. "
                             "Check the column and that both files use the same names.")
    return number


def has_header(manifests, number: int, header: Header | None) -> bool | None:
    """A first row that is a sample in the VCF is not a header. Skipping any other first row changes nothing."""
    if header:
        return not any(item.cell(0, number) in header.samples for item in manifests)
    return True if all(_ID.fullmatch(item.cell(0, number)) for item in manifests) else None


def check(manifests, number: int, skip: bool, header: Header | None) -> list[str]:
    """Stop at what would make the cohort script fail or lose a sample. Return counts to show."""
    notes = []
    for item in manifests:
        if any(len(row) < number for row in item.rows[skip:]):
            raise ValueError(f"A row of the {item.label} file has fewer than {number} columns. The script "
                             "stops at such a row, so complete or remove it.")
        ids = item.ids(number, skip)
        if not ids:
            raise ValueError(f"Column {number} of the {item.label} file has no sample names.")
        if header:
            if skip and item.cell(0, number) in header.samples:
                raise ValueError(f"The first row of the {item.label} file is a sample in the VCF. Use --header no.")
            notes.append(f"{item.label} — {sum(value in header.samples for value in ids)} of {len(ids)} names are in "
                         "the VCF.")
    for i, one in enumerate(manifests):
        for two in manifests[i + 1:]:
            if both := len(set(one.ids(number, skip)) & set(two.ids(number, skip))):
                notes.append(f"Check this — {both} names are in both {one.label} and {two.label}.")
    return notes
