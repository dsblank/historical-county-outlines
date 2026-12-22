# Historical county outlines

The boundary of every US county, and how it changed, as one small GeoJSON file
per county. Made for [Gramps Connect](https://github.com/dsblank/gramps-connect),
and usable by anything that reads GeoJSON.

All of the research is the Newberry Library's: the
[Atlas of Historical County Boundaries](https://publications.newberry.org/ahcb/)
(John H. Long, editor; Dr. William M. Scholl Center for American History and
Culture, The Newberry Library, Chicago). This repository only rearranges it.

## What's here

- `counties/<id>.geojson`: one county, with one shape for each version of its
  boundary, oldest first.
- `index.json`: every county, one per line, with its state, FIPS code, dates,
  other names it had, and the box it fits in (`bbox`: west, south, east, north).

A county keeps one file through changes of name and of state. Bartow County,
Georgia (`gas_bartow`) starts as Cass; Potter County, South Dakota
(`sds_potter`) starts as Ashmore in Dakota Territory. IDs are the Atlas's own.

Each shape has these properties:

| Property | Meaning |
| --- | --- |
| `name` | The county's latest name and state, the same on every version |
| `timespan` | `begin` and `end` dates; no `end` if it still had this boundary when the Atlas's survey stopped |
| `nameThen`, `stateThen` | What it was called, and what it was part of, at the time |
| `change` | What changed, in the Atlas's words |
| `citation` | The Atlas's source for the change |

## Good to know

- **The survey stops at the end of 2000.** Changes since then aren't here, and
  counties created since are missing.
- **Outlines are simplified**, by the Newberry, to 0.001 degrees. In the four
  states compared (Delaware, Georgia, California, Virginia) a border is
  typically about 20 m from the Atlas's full-detail one, and 95% of it within
  about 80 m. Specks of land can be missing. Don't use them to settle which
  side of a line a house was on; the full-detail state files are on the
  Atlas's site.
- Neighbouring counties share exactly the same border points.
- Areas that were in no county, and whole states and territories, are left out.
- Some FIPS codes appear twice, for example Fairfax and the part of it that was
  in the District of Columbia.

## Building it

    python3 build.py
    python3 -m unittest

This needs only Python. It downloads the Atlas's national file (about 47 MB)
once, and writes `counties/` and `index.json`.

## Terms

The Newberry says "The Atlas data is released under Creative Commons CC0 1.0
Universal (Public Domain Dedication). You may use it without requesting
permission" ([About the Atlas](https://publications.newberry.org/ahcb/about/)).
Some of the Atlas's own downloads still contain an older, non-commercial
license, which the Newberry says can be ignored
([downloads page](https://publications.newberry.org/ahcb/downloads/united_states.html)).
Credit isn't required, but please credit the Newberry Library.
