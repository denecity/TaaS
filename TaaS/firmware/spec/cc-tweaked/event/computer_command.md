<!-- Source: https://tweaked.cc/event/computer_command.html (MPL-2.0, The CC: Tweaked Developers) -->

# computer_command

The `computer_command` event is fired when the `/computercraft queue` command is run for the current command computer.

### Return Values

1. `string`: The event name.
2. `string`…: The arguments passed to the command.

### Example

Prints the contents of messages sent:

```lua
while true do
  local event = {os.pullEvent("computer_command")}
  print("Received message:", table.unpack(event, 2))
end
```
