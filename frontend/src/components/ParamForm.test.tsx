import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { describe, expect, it } from "vitest";
import { defaultsOf, type JsonSchema, missingRequired, ParamForm, resolve, unwrapNullable } from "./ParamForm";

/** Shaped like pydantic's output for a goal or skill params model. */
const SCHEMA: JsonSchema = {
  type: "object",
  title: "MineRegionGoal",
  required: ["x1", "y1", "z1"],
  properties: {
    x1: { type: "integer", title: "X1" },
    y1: { type: "integer", title: "Y1" },
    z1: { type: "integer", title: "Z1" },
    slices: { anyOf: [{ type: "integer", minimum: 1 }, { type: "null" }], default: null, title: "Slices", description: "Number of parallel slices" },
    scan_first: { type: "boolean", default: false, title: "Scan First" },
    dig_policy: { $ref: "#/$defs/DigPolicy", default: "if_needed" },
    note: { type: "string", default: "", title: "Note" },
    tags: { type: "array", items: { type: "string" }, title: "Tags" },
    items: { type: "object", additionalProperties: { type: "integer" }, title: "Items" },
    hint: { anyOf: [{ type: "array", prefixItems: [{ type: "integer" }, { type: "integer" }, { type: "integer" }] }, { type: "null" }], default: null },
    tasks: { type: "array", items: { $ref: "#/$defs/Spec" }, title: "Tasks" },
  },
  $defs: {
    DigPolicy: { type: "string", enum: ["never", "if_needed", "always"], title: "DigPolicy" },
    Spec: { type: "object", properties: { title: { type: "string" } } },
  },
};

function Harness({ onValue }: { onValue: (v: Record<string, unknown>) => void }) {
  const [v, setV] = useState<Record<string, unknown>>(defaultsOf(SCHEMA));
  return (
    <ParamForm
      schema={SCHEMA}
      value={v}
      onChange={(n) => {
        setV(n);
        onValue(n);
      }}
    />
  );
}

describe("schema helpers", () => {
  it("resolves refs and nullable unions", () => {
    expect(resolve(SCHEMA.properties?.dig_policy, SCHEMA).enum).toEqual(["never", "if_needed", "always"]);
    const [inner, nullable] = unwrapNullable(SCHEMA.properties?.slices ?? {}, SCHEMA);
    expect(nullable).toBe(true);
    expect(inner.type).toBe("integer");
    expect(inner.description).toBe("Number of parallel slices");
  });

  it("collects defaults and missing required values", () => {
    expect(defaultsOf(SCHEMA)).toEqual({ slices: null, scan_first: false, dig_policy: "if_needed", note: "", hint: null });
    expect(missingRequired(SCHEMA, { x1: 1, y1: null })).toEqual(["y1", "z1"]);
    expect(missingRequired(SCHEMA, { x1: 0, y1: 0, z1: 0 })).toEqual([]);
  });
});

describe("ParamForm", () => {
  it("renders a widget per property and reports typed values", () => {
    let last: Record<string, unknown> = {};
    const { container } = render(<Harness onValue={(v) => (last = v)} />);
    const field = (name: string) => container.querySelector(`[name="${name}"]`) as HTMLInputElement;

    fireEvent.change(field("x1"), { target: { value: "12" } });
    fireEvent.change(field("y1"), { target: { value: "-3" } });
    fireEvent.change(field("slices"), { target: { value: "4" } });
    expect(last).toMatchObject({ x1: 12, y1: -3, slices: 4 });
    fireEvent.change(field("slices"), { target: { value: "" } });
    expect(last.slices).toBeNull();

    fireEvent.change(field("dig_policy"), { target: { value: "never" } });
    expect(last.dig_policy).toBe("never");
    fireEvent.change(field("note"), { target: { value: "hi" } });
    expect(last.note).toBe("hi");
    fireEvent.change(field("tags"), { target: { value: "a, b,," } });
    expect(last.tags).toEqual(["a", "b"]);
    fireEvent.change(field("hint.0"), { target: { value: "1" } });
    fireEvent.change(field("hint.2"), { target: { value: "3" } });
    expect(last.hint).toEqual([1, undefined, 3]);

    fireEvent.click(screen.getByRole("checkbox"));
    expect(last.scan_first).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: /add/ }));
    const dict = container.querySelector('[data-dict="items"]') as HTMLElement;
    const [key, count] = Array.from(dict.querySelectorAll("input"));
    fireEvent.change(key as HTMLInputElement, { target: { value: "minecraft:coal" } });
    fireEvent.change(count as HTMLInputElement, { target: { value: "8" } });
    expect(last.items).toEqual({ "minecraft:coal": 8 });

    const json = field("tasks") as unknown as HTMLTextAreaElement;
    fireEvent.change(json, { target: { value: '[{"title": "x"}]' } });
    expect(last.tasks).toEqual([{ title: "x" }]);
    fireEvent.change(json, { target: { value: "[oops" } });
    expect(last.tasks).toEqual([{ title: "x" }]); // invalid JSON keeps the last good value
    expect(json.className).toContain("border-destructive");

    expect(screen.getByText("Number of parallel slices")).toBeInTheDocument();
    expect(screen.getAllByText("*")).toHaveLength(3);
  });

  it("says so when there is nothing to fill in", () => {
    render(<ParamForm schema={{ type: "object", properties: {} }} value={{}} onChange={() => undefined} />);
    expect(screen.getByText("No parameters.")).toBeInTheDocument();
  });
});
