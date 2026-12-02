# Find & Replace Guide

**Audience:** StructuredDocs administrators

Use **Find & Replace** to find text across supported database fields, review the
affected records, and replace every occurrence in the fields you select. This is
a bulk administrative action: replacements are saved directly and cannot be
undone from this page.

## Before you begin

- Sign in with an administrator account. The page and its search and replace
  endpoints require the `admin` role.
- Back up or export important content first if the change is difficult to
  reconstruct.
- Decide which content types should be changed. By default, all supported
  content types are selected.
- Test a specific pattern on a narrow scope before selecting a large set of
  results.

Open **Admin** on the dashboard, then choose **Find & Replace**.

## How a change works

1. Enter the text or regular expression in **Find (regex)**.
2. Enter the replacement in **Replace with**. Leave it blank to delete matched
   text.
3. Choose the regular-expression options and content types under **Search in**.
4. Select **Search** and review each result.
5. Select the matching field values to change. You can select individual rows,
   a result group, or all displayed results.
6. Review the **Replace with** value in the sticky replacement bar.
7. Select **Replace**, check the confirmation message, and then select **Yes,
   replace**.

After a replacement, StructuredDocs searches again with the same pattern and
refreshes the results.

> **Warning:** A displayed result represents one field value, not one
> occurrence. If a selected field contains the pattern more than once,
> StructuredDocs replaces every occurrence in that field.

## Search scope and fields

The content-type choices cover these models and fields:

| Search option | Fields searched |
| --- | --- |
| Topics | Topic title and content |
| Collections | Name, description, and form number |
| Projects | Name and description |
| Snippets | Title and content |
| Tasks | Title and description |
| Milestones | Name and description |
| Stakeholders | Stakeholder name, title, organization, division, department, and bio; project-stakeholder notes |
| Links | Title, description, and reference code |
| Tags | Name and description |
| Variables | Name and description |
| Publications | Title and description |
| Reviews | Review feedback, review notes, and author message; review-feedback comments, suggested text, rationale, and author responses |
| Review Sequences | Sequence name and description; step name and instructions |
| Help Links | Title and description |
| Notifications | Title and message |

Fields such as IDs, statuses, dates, relationships, link-target URLs, and other
values not listed above are not searched.

The search reports at most 500 field values. If the page shows the truncated
warning, use a more specific pattern and a smaller scope; fields after the
limit are not included in that result set.

The interface has **All** and **None** controls, but the backend currently treats
an empty scope as **all supported content**. Do not use **None** as a way to run
a zero-result search; instead leave at least the intended content type selected.

## Review results safely

Each result shows:

- the model group and record title;
- the field containing the match;
- an **HTML** badge for Topic content;
- up to 80 characters before and after the first match in that field.

Selecting a row selects the entire field value. It does not select just the
highlighted occurrence or all similar records automatically.

### Topic content and HTML

Topic content is stored as HTML. Search removes HTML tags for matching and
preview context, but replacement is applied to the raw HTML stored in the
field. As a result:

- a search result can describe visible text while the stored value contains
  intervening tags;
- a pattern that found text after tags were removed might not match the raw
  HTML during replacement;
- patterns can damage links, images, formatting, or topic structure if they
  match tag names, attribute values, or markup.

Prefer plain, specific text for Topic content. Do not use broad patterns that
can match `<`, `>`, `class`, `href`, `src`, or other HTML syntax. After replacing
Topic content, open affected topics in the editor and check formatting and
links.

## Regular expressions used by Find & Replace

Find & Replace uses the backend's Python regular-expression engine. The
following are the **three UI options** available for this feature:

| Option | Default | Meaning | Safe use |
| --- | --- | --- | --- |
| **Case-insensitive** | On | Matches upper- and lowercase letters without regard to case. | Use for terminology changes such as `colour`; review that unintended capitalization variants will also change. |
| **Multiline (^ $ match line boundaries)** | Off | Makes `^` match after a newline and `$` match before a newline, so an anchored pattern can apply to each line. | Combine with a specific prefix or suffix, for example `^Note:` with replacement `Important:`. |
| **Dot matches newline** | Off | Makes `.` include newline characters and can therefore match across lines. | Use only with a deliberately bounded pattern. Otherwise, `.*` can span far more text than intended. |

There are no other flag checkboxes in Find & Replace. The pattern itself is
Python RegEx, not JavaScript or PCRE syntax.

### Practical pattern cheat sheet

These constructs work with the regular-expression options above:

| Goal | Pattern | Example match | Caution |
| --- | --- | --- | --- |
| Match ordinary text | `legacy term` | `legacy term` | Regular-expression punctuation in a literal phrase must be escaped. |
| Match one literal punctuation character | `\.` or `\(` | `.` or `(` | A bare `.` matches any character except a newline unless **Dot matches newline** is on. |
| Match a whole word | `\bcat\b` | `cat` in `a cat`, but not `catalog` | Word boundaries behave like Python RegEx word boundaries; they do not mean whitespace on each side. |
| Match either spelling | <code>colour&#124;color</code> | `colour` or `color` | Use parentheses when the alternative is part of a larger pattern. |
| Match a character set | `gr[ae]y` | `gray` or `grey` | Keep ranges explicit. |
| Match letters, digits, or whitespace | `[A-Za-z]+`, `\d+`, or `\s+` | Runs of letters, digits, or whitespace | `\d` is not limited to ASCII digits in Python strings. |
| Match zero or more, one or more, or a quantity | `\w*`, `\w+`, or `\d{3}` | Repeated word characters or exactly three digits | A broad quantifier can match unexpectedly large ranges. Prefer a smaller bounded pattern. |
| Make a quantifier reluctant | `.{1,80}?` | A shortest match from 1 through 80 characters | Without **Dot matches newline**, `.` still does not cross line breaks. |
| Capture a value | `(\d{4})-(\d{2})-(\d{2})` | `2026-12-01` | Test the group count before using capture groups in a replacement. |
| Require the start or end of a line | `^Draft:` or `complete\.$` | A line beginning or ending as shown | Turn on **Multiline** to apply line anchors to every line instead of only the complete field value. |
| Make a small group optional | `colou?r` | `color` or `colour` | Group alternatives with parentheses if you want to make several characters optional. |

### Replacement syntax

Replacement text is processed by Python regular-expression substitution:

- `\1`, `\2`, and so on insert numbered capture groups.
- `\g<name>` inserts a named capture group.
- Enter an empty replacement to remove matches.
- A literal backslash must be entered as `\\`.
- `$1` and `$2` are literal text in replacements in this feature; they **do
  not** insert capture groups, even though the field's on-screen placeholder
  suggests that syntax.

Example:

- Find: `([A-Za-z]+), ([A-Za-z]+)`
- Replace with: `\2 \1`
- Input: `Doe, Jane`
- Result: `Jane Doe`

Review the search preview and use a narrow scope before confirming a bulk
operation. There is no separate replacement preview or undo action.

## Safe examples

### Replace a literal term

To rename `Legacy Guide` to `Current Guide`:

1. Set **Find (regex)** to `Legacy Guide`.
2. Set **Replace with** to `Current Guide`.
3. Select only the content types that should use the new name.
4. Search and review the displayed field values.
5. Select the intended results and replace them.

If the literal text contains a regular-expression metacharacter, escape it.
For example, find the literal value `v1.0` with `v1\.0`, not `v1.0`.

### Change a prefix on each line

To change lines beginning with `Note:` to `Important:`:

1. Find `^Note:`.
2. Replace with `Important:`.
3. Turn on **Multiline**.
4. Keep **Dot matches newline** off.
5. Search first and inspect the fields before replacing.

### Match a phrase across different letter case

To replace all capitalization variants of `draft only`:

1. Find `draft only`.
2. Keep **Case-insensitive** on.
3. Choose a deliberate replacement capitalization.

If capitalization matters, turn **Case-insensitive** off.

### Reformat dates with capture groups

To change `2026-12-01` to `2026/12/01`:

1. Find `(\d{4})-(\d{2})-(\d{2})`.
2. Replace with `\1/\2/\3`.
3. Keep the scope narrow and verify that other similarly formatted values
   should change.

## Limitations and warnings

- The page does not provide an undo action.
- It searches each field only once and shows one preview match, but replacement
  changes all non-overlapping matches in every selected field.
- Matching is regular-expression based even when the pattern looks like plain
  text. Characters such as `.`, `*`, `+`, `?`, `(`, `)`, `[`, `]`, `{`, `}`, `^`,
  `$`, `|`, and `\` have special meaning unless escaped.
- Leading and trailing whitespace is stripped from the **Find** pattern by the
  backend. A replacement string is not stripped.
- An invalid regular expression stops the search or replacement and displays
  the Python RegEx error.
- A field containing no text is skipped. A selected field that no longer
  contains a match is counted only if its value actually changes.
- Results and context reflect the time of the search. Another edit can change
  a record before you confirm; the replacement operation uses the field's
  current stored value.
- The **Dot matches newline** option and expressions such as `.*` or `.+` can
  consume large sections of content.
- Replacements to review, notification, publication, or other operational
  text can affect content beyond authoring documents. Include only the
  content types you intend to change.

## Troubleshooting

### Search says the pattern is invalid

Check that each opening parenthesis or bracket has a matching closing
character, and escape literal regular-expression punctuation. The error shown
under the Find field comes from Python's RegEx compiler.

### A search found Topic content, but the result did not change

Topic matching is performed after a lightweight tag removal step, while
replacement runs on raw HTML. The visible text may be interrupted by tags in
storage. Use a simpler exact phrase or edit the topic directly.

### The page says 500 results are shown

Only the first 500 matching fields are returned. Refine the phrase, reduce the
scope, or run separate narrowly scoped searches before replacing.

### The replaced number is lower than the number selected

The success count is the number of field values that changed, not the number of
text occurrences. Selected fields are not counted when their current value is
empty, no longer matches, or produces the same value.

### The replacement contains `$1`

Use `\1` for a numbered group. `$1` is inserted literally by the Python
replacement engine used by this feature.

## Related guidance

- [StructuredDocs user guide](USER_GUIDE.md)
- [Documentation hub](README.md)
