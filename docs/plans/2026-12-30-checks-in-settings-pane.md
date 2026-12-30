Status: internal: the build plan of the settings pane's Checks tab.

# How strictly iaso checks, chosen in the settings pane

INT-191, SR-711, DEC-1262.

1. `src/iaso/levels.py`: `machine()` says what the machine's file sets (the profile in force, the
   checks with a level of their own, a line iaso cannot read); `set_machine(preset)` replaces the
   lines that set everything (`preset`, `*`) and keeps every other line as written, comments too.
   An unreadable file is left alone and its line named.
2. `src/iaso/settingspane.py`: a fifth tab, `checks`, read from and saved through those two. The
   names are `understand.profile.PROFILES`' own; each has a short pane line.
3. `plugin/hooks/register.tsx`, `iaso.ts`, `text.ts`, `types/index.d.ts`: the Checks tab, drawn with
   the choices Self-fix already uses.

## Tests, one per example of SR-711

| Example | Test |
|---|---|
| EX-1 | `tests/mod/test_settings_pane.py::test_sr711_ex1_the_checks_tab_names_the_three_profiles` |
| EX-2 | `tests/mod/test_settings_pane.py::test_sr711_ex2_a_press_is_saved_here_and_the_next_edit_follows` |
| EX-3 | `tests/mod/test_settings_pane.py::test_sr711_ex3_a_check_with_its_own_level_keeps_it` |
| EX-4 | `tests/mod/test_settings_pane.py::test_sr711_ex4_levels_that_fit_no_profile_mark_none` |
| EX-5 | `tests/mod/test_settings_pane.py::test_sr711_ex5_an_unreadable_line_is_named_and_kept` |
| EX-6 | `tests/mod/test_settings_pane.py::test_sr711_ex6_no_change_without_the_owners_press` |
| EX-7 | `tests/mod/test_settings_pane.py::test_sr711_ex7_a_loop_with_a_pick_keeps_it` |

The drawn tab: `tests/plugin/mod/settings.test.tsx`.

## Cost and limits

One choice for the whole machine. A strictness per model waits as idea I-27: iaso records no
session's model, and the merge check runs outside any session.
