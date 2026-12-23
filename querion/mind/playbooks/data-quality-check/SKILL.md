---
name: data-quality-check
description: Check whether data can be trusted. Use when a number looks wrong, two reports disagree, a table seems late or empty, or someone asks "is this data right?"
---
# Data quality check

Find out whether the data is late, incomplete, repeated or misread, and what that does to the number in question.

## Steps
1. Late: the newest row, and the rows for each of the last 14 days. A gap or a sudden drop to zero is the load, seldom the business.
2. Repeated: count the rows and the different keys. If they differ, find a few keys that occur twice.
3. Lost or multiplied by a join: count the rows before and after each join, and add up the main amount both times. Both must stay the same.
4. Empty: the share of empty values in the columns that the number needs, by month. A jump shows when something broke.
5. Impossible: negative amounts, dates in the future or before the company began, totals that aren't the sum of their lines.
6. Misread: UTC or local time, paise or rupees, with or without tax, test and cancelled rows, a status that was added later.

## When two reports disagree
- Put both definitions next to each other: which rows, which date, which status, which time zone, with or without tax and refunds.
- Read both for one single day, then for one single order. The difference is nearly always one of the six points above.

## The answer
- First sentence: can the number be used or not, and for which period.
- Then each problem with its size: rows, share, and what it does to the figure in money.
- Then who could fix it and where: in the app, in the load or in the definition.
- If nothing is wrong, say what you checked.
