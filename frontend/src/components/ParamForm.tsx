/**
 * A form built from a JSON schema (pydantic's output: `properties`, `required`, `$defs`/`$ref`, `anyOf` with null,
 * `enum`, `default`, arrays, dicts, tuples). Used for skill params, goal params and expanders. Values that don't fit a
 * widget (lists of objects, unions) get a JSON editor.
 */
import { PlusIcon, XIcon } from "lucide-react";
import { useState } from "react";
import { NativeSelect } from "@/components/layout";
import { Button } from "@/components/ui/button";
import { Input, Textarea } from "@/components/ui/input";
import { Checkbox, Label } from "@/components/ui/primitives";
import { cn } from "@/lib/utils";

export type JsonSchema = {
  type?: string | string[];
  title?: string;
  description?: string;
  default?: unknown;
  enum?: unknown[];
  const?: unknown;
  properties?: Record<string, JsonSchema>;
  required?: string[];
  items?: JsonSchema;
  prefixItems?: JsonSchema[];
  additionalProperties?: JsonSchema | boolean;
  anyOf?: JsonSchema[];
  oneOf?: JsonSchema[];
  allOf?: JsonSchema[];
  $ref?: string;
  $defs?: Record<string, JsonSchema>;
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
  exclusiveMaximum?: number;
  minLength?: number;
  maxLength?: number;
};

type Values = Record<string, unknown>;

/** Follows `$ref` (into the root's `$defs`) and single-element `allOf`. */
export function resolve(s: JsonSchema | undefined, root: JsonSchema): JsonSchema {
  let cur = s ?? {};
  for (let i = 0; i < 10; i++) {
    if (cur.$ref) {
      const name = cur.$ref.split("/").pop() ?? "";
      const { $ref: _ref, ...rest } = cur;
      cur = { ...(root.$defs?.[name] ?? {}), ...rest };
    } else if (cur.allOf?.length === 1) {
      const { allOf, ...rest } = cur;
      cur = { ...(allOf[0] as JsonSchema), ...rest };
    } else break;
  }
  return cur;
}

/** `anyOf: [X, {type: null}]` → `[X, true]`. */
export function unwrapNullable(s: JsonSchema, root: JsonSchema): [JsonSchema, boolean] {
  const alts = s.anyOf ?? s.oneOf;
  if (alts) {
    const nonNull = alts.filter((a) => a.type !== "null");
    if (nonNull.length === 1 && nonNull.length < alts.length) {
      const { anyOf: _a, oneOf: _o, ...rest } = s;
      return [{ ...resolve(nonNull[0], root), ...rest }, true];
    }
  }
  if (Array.isArray(s.type) && s.type.includes("null")) {
    const t = s.type.filter((x) => x !== "null");
    return [{ ...s, type: t.length === 1 ? t[0] : t }, true];
  }
  return [s, false];
}

/** Default values of a schema's properties (only those with a `default`). */
export function defaultsOf(schema: JsonSchema): Values {
  const out: Values = {};
  for (const [k, p] of Object.entries(schema.properties ?? {})) {
    const r = resolve(p, schema);
    if (r.default !== undefined) out[k] = structuredClone(r.default);
  }
  return out;
}

/** Required properties without a value. */
export function missingRequired(schema: JsonSchema, value: Values): string[] {
  return (schema.required ?? []).filter((k) => value[k] === undefined || value[k] === null || value[k] === "");
}

function label(key: string, s: JsonSchema): string {
  return s.title ?? key.replace(/_/g, " ");
}

function JsonEditor({ name, value, onChange, disabled }: { name: string; value: unknown; onChange: (v: unknown) => void; disabled?: boolean }) {
  const [text, setText] = useState(() => (value === undefined ? "" : JSON.stringify(value, null, 1)));
  const [bad, setBad] = useState(false);
  return (
    <Textarea
      name={name}
      className={cn("min-h-16 font-mono text-xs", bad && "border-destructive")}
      value={text}
      disabled={disabled}
      onChange={(e) => {
        setText(e.target.value);
        if (!e.target.value.trim()) {
          setBad(false);
          onChange(undefined);
          return;
        }
        try {
          onChange(JSON.parse(e.target.value));
          setBad(false);
        } catch {
          setBad(true);
        }
      }}
    />
  );
}

function DictEditor({
  name,
  value,
  valueSchema,
  onChange,
  disabled,
}: {
  name: string;
  value: Record<string, unknown> | undefined;
  valueSchema: JsonSchema;
  onChange: (v: Record<string, unknown> | undefined) => void;
  disabled?: boolean;
}) {
  const rows = Object.entries(value ?? {});
  const numeric = valueSchema.type === "integer" || valueSchema.type === "number";
  const set = (next: [string, unknown][]) => onChange(next.length ? Object.fromEntries(next) : undefined);
  return (
    <div className="grid gap-1" data-dict={name}>
      {rows.map(([k, v], i) => (
        <div key={i} className="flex gap-1">
          <Input
            className="h-8 font-mono text-xs"
            value={k}
            placeholder="key"
            disabled={disabled}
            onChange={(e) => set(rows.map((r, j) => (j === i ? [e.target.value, r[1]] : r)))}
          />
          <Input
            className="h-8 w-24 font-mono text-xs"
            type={numeric ? "number" : "text"}
            value={v === undefined || v === null ? "" : String(v)}
            disabled={disabled}
            onChange={(e) =>
              set(rows.map((r, j) => (j === i ? [r[0], numeric ? Number(e.target.value) : e.target.value] : r)))
            }
          />
          <Button variant="ghost" size="icon-sm" disabled={disabled} onClick={() => set(rows.filter((_, j) => j !== i))} aria-label="remove">
            <XIcon />
          </Button>
        </div>
      ))}
      <Button variant="outline" size="sm" className="w-fit" disabled={disabled} onClick={() => set([...rows, ["", numeric ? 1 : ""]])}>
        <PlusIcon /> add
      </Button>
    </div>
  );
}

function FieldInput({
  name,
  schema,
  root,
  value,
  required,
  onChange,
  disabled,
}: {
  name: string;
  schema: JsonSchema;
  root: JsonSchema;
  value: unknown;
  required: boolean;
  onChange: (v: unknown) => void;
  disabled?: boolean;
}) {
  const [s, nullable] = unwrapNullable(resolve(schema, root), root);
  const optional = nullable || !required;
  const type = Array.isArray(s.type) ? undefined : s.type;
  if (s.enum) {
    return (
      <NativeSelect
        name={name}
        value={value === undefined || value === null ? "" : String(value)}
        disabled={disabled}
        onChange={(e) => {
          const raw = e.target.value;
          if (raw === "") return onChange(undefined);
          const hit = s.enum?.find((x) => String(x) === raw);
          onChange(hit ?? raw);
        }}
      >
        {optional || value === undefined ? <option value="">{s.default !== undefined ? `default (${String(s.default)})` : "-"}</option> : null}
        {s.enum.map((x) => (
          <option key={String(x)} value={String(x)}>
            {String(x)}
          </option>
        ))}
      </NativeSelect>
    );
  }
  if (type === "boolean") {
    return (
      <Checkbox
        name={name}
        checked={value === undefined ? s.default === true : value === true}
        disabled={disabled}
        onCheckedChange={(c) => onChange(c === true)}
      />
    );
  }
  if (type === "integer" || type === "number") {
    return (
      <Input
        name={name}
        type="number"
        step={type === "integer" ? 1 : "any"}
        min={s.minimum ?? s.exclusiveMinimum}
        max={s.maximum ?? s.exclusiveMaximum}
        placeholder={s.default !== undefined && s.default !== null ? String(s.default) : undefined}
        value={value === undefined || value === null ? "" : String(value)}
        disabled={disabled}
        onChange={(e) => {
          if (e.target.value === "") return onChange(optional ? null : undefined);
          const n = Number(e.target.value);
          onChange(type === "integer" ? Math.trunc(n) : n);
        }}
      />
    );
  }
  if (type === "string") {
    return (
      <Input
        name={name}
        placeholder={typeof s.default === "string" ? s.default : undefined}
        value={typeof value === "string" ? value : ""}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value === "" && optional ? null : e.target.value)}
      />
    );
  }
  if (type === "array" && s.prefixItems) {
    const arr = Array.isArray(value) ? value : [];
    return (
      <div className="flex gap-1" data-tuple={name}>
        {s.prefixItems.map((p, i) => (
          <Input
            key={i}
            name={`${name}.${i}`}
            type={resolve(p, root).type === "string" ? "text" : "number"}
            className="w-24"
            value={arr[i] === undefined || arr[i] === null ? "" : String(arr[i])}
            disabled={disabled}
            onChange={(e) => {
              const next = s.prefixItems?.map((_, j) => (j === i ? e.target.value : arr[j])) ?? [];
              const typed = next.map((x, j) => (resolve(s.prefixItems?.[j], root).type === "string" ? x : x === "" || x === undefined ? undefined : Number(x)));
              onChange(typed.every((x) => x === undefined) ? (optional ? null : undefined) : typed);
            }}
          />
        ))}
      </div>
    );
  }
  if (type === "array") {
    const item = resolve(s.items, root);
    if (item.type === "string" || item.type === "integer" || item.type === "number") {
      const arr = Array.isArray(value) ? value : [];
      return (
        <Input
          name={name}
          placeholder="comma separated"
          value={arr.join(", ")}
          disabled={disabled}
          onChange={(e) => {
            const parts = e.target.value.split(",").map((x) => x.trim()).filter(Boolean);
            onChange(item.type === "string" ? parts : parts.map(Number).filter((n) => !Number.isNaN(n)));
          }}
        />
      );
    }
    return <JsonEditor name={name} value={value} onChange={onChange} disabled={disabled} />;
  }
  if (type === "object" && s.properties) {
    return (
      <div className="rounded-md border p-2">
        <ParamForm
          schema={{ ...s, $defs: root.$defs }}
          value={(value as Values) ?? {}}
          onChange={(v) => onChange(v)}
          disabled={disabled}
          prefix={`${name}.`}
        />
      </div>
    );
  }
  if (type === "object" && s.additionalProperties && typeof s.additionalProperties === "object") {
    const vs = resolve(s.additionalProperties, root);
    if (vs.type === "integer" || vs.type === "number" || vs.type === "string") {
      return (
        <DictEditor
          name={name}
          value={value as Record<string, unknown> | undefined}
          valueSchema={vs}
          onChange={onChange}
          disabled={disabled}
        />
      );
    }
  }
  return <JsonEditor name={name} value={value} onChange={onChange} disabled={disabled} />;
}

export function ParamForm({
  schema,
  value,
  onChange,
  disabled,
  prefix = "",
  only,
}: {
  schema: JsonSchema;
  value: Values;
  onChange: (v: Values) => void;
  disabled?: boolean;
  prefix?: string;
  /** Show only these properties (in this order). */
  only?: string[];
}) {
  const props = schema.properties ?? {};
  const keys = only ?? Object.keys(props);
  const required = new Set(schema.required ?? []);
  if (!keys.length) return <p className="text-xs text-muted-foreground">No parameters.</p>;
  return (
    <div className="grid gap-3" data-param-form={prefix || "root"}>
      {keys.map((k) => {
        const p = props[k];
        if (!p) return null;
        const r = resolve(p, schema);
        const [inner] = unwrapNullable(r, schema);
        const isBool = inner.type === "boolean";
        const field = (
          <FieldInput
            name={`${prefix}${k}`}
            schema={p}
            root={schema}
            value={value[k]}
            required={required.has(k)}
            disabled={disabled}
            onChange={(v) => {
              const next = { ...value };
              if (v === undefined) delete next[k];
              else next[k] = v;
              onChange(next);
            }}
          />
        );
        return (
          <div key={k} className={cn("grid gap-1", isBool && "flex items-center gap-2")}>
            {isBool ? field : null}
            <Label className="text-xs">
              {label(k, r)}
              {required.has(k) ? <span className="text-destructive"> *</span> : null}
            </Label>
            {isBool ? null : field}
            {r.description ? <p className="text-[11px] text-muted-foreground">{r.description}</p> : null}
          </div>
        );
      })}
    </div>
  );
}
