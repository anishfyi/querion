---
name: cohort-check
description: See whether customers come back. Use for retention, repeat purchase, churn, lifetime value by signup month, or "are newer customers as good as older ones?"
---
# Cohort check

A cohort is everyone who started in the same month. Their later months show whether they stay.

## Steps
1. Decide what starts a customer (first order, signup) and what counts as coming back (another order, a login, a payment). Say it in the answer.
2. Take the first event of each customer over all time, not only inside the period you show. Otherwise old customers look new.
3. Read one row for each start month and each month after it, with the number of different customers who were active. Leave out cancelled and test orders.
4. Divide by the size of the cohort at its start. A month that isn't over yet has fewer returns, so leave it out or mark it.
5. Compare cohorts at the same age: month 1 with month 1, never the total so far of an old cohort with that of a new one.

## Take care
- A cohort of fewer than about 50 customers jumps around by chance. Put small ones together by quarter.
- Repeat purchase depends on what is sold. For saris six months may be right, and for groceries one week.
- When customers can buy without an account, the same person may be there twice. Say so if there is no better key.

## The answer
- First sentence: the share that comes back after one period, for recent and for older cohorts.
- Then whether it gets better or worse, and since which cohort.
- One heatmap or table with cohorts as rows and months since the start as columns.
