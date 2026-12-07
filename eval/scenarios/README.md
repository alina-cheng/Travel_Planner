# Evaluation scenarios

One YAML file per scenario. You can edit these; the build agents cannot.

- `public_prompt`: what the traveller first types (deliberately incomplete).
- `form`: the same information, as the Interview tab's form fields. Only what the prompt says.
- `persona`: hidden facts. The simulated traveller answers the agent's follow-up questions from
  these and nothing else; the no-tools baseline gets all of them up front, so it is never at an
  information disadvantage.
- `checklist`: hidden constraints the judge scores each plan against (constraint coverage).
