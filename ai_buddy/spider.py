"""Slurm settings for commands that users submit on Spider themselves."""

from dataclasses import dataclass
import re
from shlex import quote


# Longest wall time in hours, from Spider's "Compute on Spider" page (checked 30 December 2026).
START = "Run this in an empty folder of your own. The result is written there."
PARTITIONS = {"normal": 120, "short": 12, "infinite": 720}
GB_PER_CORE = 8


@dataclass(frozen=True)
class Job:
    """Memory follows the cores. The time is an upper limit, a finished job stops earlier."""

    cores: int
    time: str
    partition: str = "normal"

    def __post_init__(self):
        if self.partition not in PARTITIONS:
            raise ValueError("Choose the partition from " + ", ".join(PARTITIONS) + ".")
        if type(self.cores) is not int or not 1 <= self.cores <= (8 if self.partition == "short" else 60):
            raise ValueError("Choose 1 to 60 cores, or at most 8 on the short partition.")
        match = re.fullmatch(r"(\d{1,3}):([0-5]\d):([0-5]\d)", self.time, re.ASCII)
        seconds = sum(int(part) * unit for part, unit in zip(match.groups(), (3600, 60, 1))) if match else 0
        if not 0 < seconds <= PARTITIONS[self.partition] * 3600:
            raise ValueError(f"Give the time as HH:MM:SS, at most {PARTITIONS[self.partition]} hours "
                             f"on {self.partition}.")

    def change(self, *, cores=None, time=None, partition=None):
        partition = partition or self.partition
        if time is None and int(self.time.split(":")[0]) > PARTITIONS[partition]:
            time = f"{PARTITIONS[partition]}:00:00"
        return Job(self.cores if cores is None else cores, time or self.time, partition)

    @property
    def limits(self) -> str:
        return (f"The job gets {self.cores} core{'s' * (self.cores > 1)}, {self.cores * GB_PER_CORE} GB of memory "
                f"and at most {self.time} (hours:minutes:seconds). Change this with --cores, --time or --partition.")

    @property
    def flags(self) -> str:
        return f"-p {self.partition} -c {self.cores} -t {self.time}"

    def wrap(self, name: str, command: list[str], *, guard: str = "") -> str:
        """One sbatch command with an option on each line. The job uses the active conda environment."""
        return f"sbatch {self.flags} -J {name} -o {name}.%j.log --wrap {quote(guard + lines(command))}"

    def script(self, name: str, command: str) -> str:
        """The text of a job file, for a command that is too long to paste."""
        if "\n" in command:
            raise ValueError("Use one command line.")
        return "\n".join([
            "#!/bin/bash", f"#SBATCH --job-name={name}", f"#SBATCH --partition={self.partition}",
            "#SBATCH --nodes=1", f"#SBATCH --cpus-per-task={self.cores}", f"#SBATCH --time={self.time}",
            "#SBATCH --output=%x.%j.log", "set -euo pipefail", command, "",
        ])


def lines(command: list[str]) -> str:
    """Put each option and its values on its own line, as in the SNPs_buddy README."""
    result = ""
    for word in command:
        result += (" \\\n  " if word.startswith("--") else " ") + quote(word)
    return result.strip()


def follow(name: str) -> str:
    return (f"Follow the job with squeue --me. If it fails, {name}.<job number>.log says why and the table "
            "can be incomplete.")


# One pass over the file and two busy processes at most, or a table of plot points kept in memory.
STREAM = Job(2, "12:00:00")
IN_MEMORY = Job(4, "24:00:00")
