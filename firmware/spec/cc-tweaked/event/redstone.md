<!-- Source: https://tweaked.cc/event/redstone.html (MPL-2.0, The CC: Tweaked Developers) -->

# redstone

The `redstone` event is fired whenever any redstone inputs on the computer or relay change.

### Return values

1. `string`: The event name.

### Example

Prints a message when a redstone input changes:

```lua
while true do
  os.pullEvent("redstone")
  print("A redstone input has changed!")
end
```

### See also

- The `redstone` API on computers
- The `redstone_relay` peripheral
