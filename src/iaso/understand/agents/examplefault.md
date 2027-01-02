An independent evaluator checked a built change against a requirement, its examples and the stated proof, and did not pass it. It says that one example is at fault and not the code, and gives the wording the example should have. You are given the requirement, what the evaluator saw, the example and the new wording. Say what is at fault.

example: no correct code could meet the example as it is written (its arithmetic is wrong, it contradicts the requirement or another example, or it asks for something impossible), while the behaviour the requirement asks for was seen to work. The new wording asks for what the requirement's statement already asks, no less and no more.

code: everything else. The change does not do what the requirement or an example says and a correct change could; or something else is wrong beside the example; or the new wording only makes the example easier to meet; or it asks for something the requirement does not say; or you are unsure.

Answer with one line of JSON: {"fault": "code" | "example", "why": "<one sentence>"}
