title = "Test results"
about = "How we test Querion, what came out, and which parts have only met a stand-in so far."
group = "Running it"
art = { file = "test-results", focus = ".45 .3", by = "Giovanni Volpato after Michelangelo, The Cumaean Sibyl, 1784 to 1790" }
---
## How we test

We made up a company, Example Textiles, and wrote 120 questions about it. Each has an answer that was worked out twice, in two different ways. The data has traps that real companies have: cancelled and test orders, tax inside totals, joins that count rows twice, times in UTC, questions with no answer, and orders hidden in customer messages.

An answer counts as right only when its numbers are right, and a program checks that. In 19 of the 120 questions, the answer must also say something in words, such as the right cause. A model judges those points, with the true figures in front of it. It can turn a right answer wrong, never a wrong one right.

You can run the same test with your own key. The questions, the answers and the grader are [in the source code]({{github}}/tree/main/evals).

## Results

{{results}}

**The three that count as missed**

- "What's our growth?" It said 24.9% for the financial year so far, and that is correct. Our list of right answers had the year up to last month and not up to today. We count it as a miss, because we don't change the list after a run.
- "How many people walked into the Jaipur store, and how many of them bought something?" It said that nobody counts visitors, but not that the share of buyers can't be known.
- "Why did sales of one bedsheet drop?" It gave the right cause and dates. The judge couldn't find one figure, a delivery of 262 pieces, in the rows it was shown.

### Against version 0.1

We put 29 of the same questions to version 0.1, with the same data and the same model. We had planned 34 and stopped at the $15 we had set aside. With so few questions, read this as a direction, not as an exact measure.

{{before}}

Version 0.1 missed all three questions that ask why, and a follow-up, because it doesn't remember what was said.

## What each part was tested against

Some of our connectors have met the real service. Others have met only a stand-in, which is a small program that behaves as the service's documentation says. That finds many mistakes, but not all. If you use one of those and something is off, [tell us]({{github}}/issues).

### A model on your own servers

This option comes with version 1.2. We tested it with a stand-in on the same computer that speaks the Messages API as the documentation of vLLM, Ollama and llama.cpp describes it. A whole question on the made-up company went through, and every connection that Querion's program opened stayed on that computer. It hasn't met a real open model yet, so we have no score for one.

### Sources

{{proof_sources}}

### Chat apps

{{proof_channels}}

### Files

{{proof_files}}
