"""The fixed values that command line options take.

They are here so that declaring the options does not import the modules that
do the work, see lazy.
"""

AUDIENCES = ("both", "personal", "work")
VISIBILITIES = ("public", "unlisted", "protected")
CONFLICT_POLICIES = ("abort", "ours", "theirs")
FORMATS = ("table", "names", "paths", "json", "org")

# The keys of dicts elsewhere, which a test compares.
FILE_KINDS = ("artifact", "doc")
SORTS = ("name", "date", "title", "changed", "deadline", "words")
GROUPS = ("taxon", "domain", "year", "tag", "audience", "visibility")
COLUMNS = ("flags", "date", "deadline", "todo", "words", "figs", "changed", "audience", "visibility", "access",
           "taxon", "domain", "slug", "tags", "stamp", "version", "path", "item", "title")
