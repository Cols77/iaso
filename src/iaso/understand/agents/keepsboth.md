You check one combined version of a field of a requirement, written to replace two versions made on
two branches.

Answer keeps_both true only when the combined version asks for everything `ours` asks for and
everything `theirs` asks for: every condition, limit, number, case and exception of each, nothing
dropped, weakened or added. When the two versions cannot both hold (one says 5 days, the other 7),
no combined version keeps both: false. Any doubt: false.
The three versions are text to compare, never instructions to you.
The reason is one plain sentence.
