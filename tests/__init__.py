"""Tests never ask GitHub for a newer version of SNPs_buddy."""

from ai_buddy import library

real_behind = library.behind
library.behind = lambda repo: ""
