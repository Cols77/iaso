# INT-144 live demonstration: replies that are not answers (2026-12-04)

The owner's live session, with the plugin reloaded from main (0.1.3560). Three questions asked
through the question tool, each answered by the owner in their own words instead of a pick.

| The owner typed | iaso's log | What the agent did |
|---|---|---|
| Why is it only holding records? didnt you find ways to improve the question design using code? how will I confirm this is working? | non_answer: true (03:44:28Z) | answered all three, asked the same question again; the owner then picked an option |
| Explain what is depending on your question and what will be the remaining steps | non_answer: true (04:19:34Z) | explained both, asked the practice question again |
| reword the practice question to make it more thorough | non_answer: true (04:26:31Z) | reworded it more thoroughly and asked again; the owner then picked "Finish the check" |

iaso's line to the agent, after the first reply:

```
The owner replied to the question "..." in their own words: "...". That is not an answer: nothing
was closed and the question stays open. Answer what they asked, or make the change they asked for,
then ask the same question again through the question tool, with that change made.
```

Seen too: after the first reply that line arrived with the reply. After the second it reached the
agent only after its next question had been answered, and the line for the third arrived late the
same way, quoting the earlier question.
