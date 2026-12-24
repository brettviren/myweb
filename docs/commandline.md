# Command line option conventions

Read this before adding or changing an option in `src/myweb/cli.py`.

## Rules

- **A letter has one meaning in every command**, and a long option has the same
  letter (or none) wherever it appears. `tests/test_cli.py` enforces both.
  The one exception is `completions`, whose options (`-s/--shell`,
  `-o/--output`, `-i/--install`, `-f/--force`) are the same in all of my
  programs instead.
- **Same meaning, same name.** Reuse a long name from below rather than invent a
  synonym (`--message`, not `--note`; `--commit`, not `--save`).
- **Letters are for common options.** Give a new option only a long name unless
  it will be typed often. If its natural letter is taken, it gets no letter.
- **Share definitions.** Options used by several commands are defined once in
  `cli.py`: `where_options`, `domain_option`, `summary_option`,
  `access_options`, `commit_option`, `taxa_option`.

## Letters in use

| Letter | Long | Meaning |
|--------|------|---------|
| `-a` | `--all` | everything, instead of naming items or targets |
| `-c` | `--columns` | table columns |
| `-d` | `--date` | an item's date, `YYYY-MM-DD` |
| `-D` | `--domain` | top directory of a talk, or of a nested artifact or doc |
| `-f` | `--format` | output format |
| `-g` | `--group` | group the output |
| `-h` | `--help` | accepted by every command |
| `-l` | `--limit` | at most this many |
| `-m` | `--message` | text: a commit message, a reason, an initial body |
| `-n` | `--dry-run` | only say what would be done |
| `-q` | `--quiet` | say less |
| `-r` | `--reverse` | reverse the order |
| `-s` | `--sort` | sort order |
| `-t` | `--tag` | a tag, or a talk's keyword |
| `-T` | `--title` | an item's title |
| `-u` | `--uncommitted` | only items with uncommitted files |
| `-w` | `--what` | which part of an item |
| `-x` | `--taxon` | a taxon, singular or plural |

The general options, given before the command, are apart from these:
`-c/--config`, `-s/--site` and `-V/--version`.

## Long only

These have no letter: `--target`, `--commit`, `--summary`, `--author`,
`--audience`, `--visibility`, `--access`, `--draft`, `--drafts`, `--slug`,
`--from`, `--since`, `--until`.

## Adding an option

Look for its meaning above first. If it takes a new letter, add it to the table,
and update `README.org` if it shows the command. Then run
`uv run pytest tests/test_cli.py`.
