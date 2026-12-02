# Glossary — processes and Petri nets

## Petri net

A **Petri net** is a formal model of a process. A **place** is a state or a queue.
A **transition** is an activity or an event. A **token** is a case in flight. A
**marking** is the distribution of tokens across places. Firing a transition
consumes tokens from its input places and produces tokens in its output places.

## Workflow net

A **workflow net** has one source place, one sink place, and every node is on a
path from source to sink. It is the standard shape for a business process.

## Conformance

**Token replay** counts how many tokens can be replayed by the model.
**Alignments** compute the cheapest sequence of model moves and log moves. High
fitness does not imply high precision; report both.

## AI Intervention Score

The score is `Priority = (V × F × A) / E`, normalized to 0–100. `A` is
automatability, `V` is value, `F` is feasibility, `E` is effort. The score is
deterministic; the LLM only extracts features and narrates.

## Bottleneck

A **bottleneck** is the activity or queue with the largest contribution to cycle
time. Waiting time and service time must be separated before calling it a
bottleneck.
