Carries messages between this project's @ultimate and the other lanes that bld knows on this computer.

It does something only in projects listed under `ultimate` in `~/.bld/settings.json`; `bld setup` writes that list. In every other project, and in one that you told Ultimate not to trust, it has no tool and starts nothing.

- **In:** bld saves a message and calls the `collect` action, without any text. The add-on runs `bld collect`, hands each message to @ultimate with the message id as request id, so a repeat arrives once, and records with `bld taken` that it is queued or read. It also collects when Ultimate starts. While Ultimate is paused, messages wait in its queue until Play.
- **Out:** the tool `lane_message`, for @ultimate and its own threads. It starts bld directly, so bld can tell which project speaks. `bld send` from an agent's shell is refused.
- **In the chat:** a message from a lane is shown as a card that names its sender. It is never shown as your own input.

`state` answers `idle`, `busy` or `paused`.
