bld's built-in Pi Durable messaging add-on carries messages between this project's @ultimate and the other lanes that bld knows on this computer.

`bld setup` writes the project list under `ultimate` in `~/.bld/settings.json`. In an unlisted project, or one you told bld's Pi Durable runtime to distrust, the add-on exposes no tool and starts nothing.

- **In:** bld saves a message and calls the `collect` action, without any text. The add-on runs `bld collect`, hands each message to @ultimate with the message id as request id, so a repeat arrives once, and records with `bld taken` that it is queued or read. It also collects when the Pi Durable session starts. While the session is paused, messages wait in its queue until Play.
- **Out:** the tool `lane_message`, for @ultimate and its own threads. It starts bld directly, so bld can tell which project speaks. `bld send` from an agent's shell is refused.
- **In the chat:** a message from a lane is shown as a card that names its sender. It is never shown as your own input.

`state` answers `idle`, `busy` or `paused`.
