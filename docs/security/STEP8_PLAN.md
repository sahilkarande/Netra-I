# Protected exams, step 8: images and bulk import for contributors

Planned and built 17 Dec 2026. Builds on step 7 (sealed question bank). Tests: `tests/test_bank_import.py`.

## What contributors get

1. **Images, one by one.** The "Add a question" form takes an optional image for the question and
   for each option A-D. An option may be an image only; the question needs text or an image.
2. **Bulk import.** One file of questions as **Excel (.xlsx)**, **XML** or **JSON**, plus an
   optional **ZIP of images** that the rows name by file name. Sample files to download for each
   format.
3. **Check before sealing.** An import is read and checked first; the contributor sees every row
   (kind, tags, the start of the text, how many images) and any errors by row number. Nothing is
   saved until they press "Seal N questions". All or nothing: one bad row stops the whole file.

## Decisions

| # | Question | Decision |
|---|---|---|
| D15 | Where do images live? | **Inside the sealed question**, with its text. Nobody (contributor, faculty, admin, backups) can see an image before the ESO releases the paper, same as the text. No image files on disk. |
| D16 | What is done to an uploaded image? | Re-drawn with Pillow: PNG, JPEG, WebP or GIF (first frame) in, at most 1600 px on the long side, metadata removed, saved as JPEG (PNG if transparent). Up to 5 MB in, very large pixel counts refused. This also strips anything hidden in the file. |
| D17 | How do bulk rows point at images? | Columns `question_image`, `image_a` ... `image_d` hold a file name from the ZIP (folders ignored, case ignored). Same columns in all three formats. |
| D18 | Where is an import held between "check" and "seal"? | In the server's memory only, for 15 minutes, for that contributor and exam. Never written to disk or the database in plain text. A restart drops it. |
| D19 | Limits | 500 questions per file, file up to 5 MB, ZIP up to 15 MB and 1000 images. XML is read with `defusedxml` (no entity tricks). |

## Columns (all formats)

`kind` (mcq, short, long) · `section` · `difficulty` (easy, medium, hard) · `question` ·
`option_a` ... `option_d` · `correct` (A-D, multiple choice) · `accepted` (short answer, several
separated by `|`) · `question_image` · `image_a` ... `image_d`.

- **Excel:** first sheet, first row is the header.
- **JSON:** a list of objects, or `{"questions": [...]}`. `accepted` may also be a list.
- **XML:** `<questions><question><kind>mcq</kind>...</question></questions>`, one child per column.

## Students

The take page shows the question image under the text and option images inside the options, from
the decrypted paper (inline, not a separate address that could be fetched later). The result page
keeps the questions sealed, as before.
