/** Short names for the generated OpenAPI schemas (`generated.ts` is written by `scripts/gen_types.py`). */
import type { components, Topic, TopicPayloads } from "./generated";

type S = components["schemas"];

export type { Topic, TopicPayloads };

export type TurtleRecord = S["TurtleRecord"];
export type TurtleStatus = NonNullable<TurtleRecord["status"]>;
export type Pose = S["Pose"];
export type HealthFlag = S["HealthFlag"];
export type ItemStack = S["ItemStack"];
export type Swarm = S["Swarm"];
export type SwarmPolicies = S["SwarmPolicies"];
export type SwarmIn = S["SwarmIn"];
export type ContainerView = S["ContainerView"];
export type Goal = S["Goal"];
export type GoalStatus = NonNullable<Goal["status"]>;
export type GoalView = S["GoalView"];
export type GoalIn = S["GoalIn"];
export type GraphView = S["GraphView"];
export type GraphVersion = S["GraphVersion"];
export type GraphPatch = S["GraphPatch"];
export type TaskSpec = S["TaskSpec"];
/** Graph patch operations as sent (the generated types mark defaulted fields required, as responses carry them). */
export type PatchOp =
  | { op: "add_task"; task: Partial<TaskSpec> & { title: string; skill: string } }
  | { op: "remove_task"; task_id: string; bridge?: boolean }
  | {
      op: "update_task";
      task_id: string;
      title?: string;
      params?: Record<string, unknown>;
      preferred_turtle?: number | null;
      clear_preferred_turtle?: boolean;
      max_attempts?: number;
      position_hint?: [number, number, number] | null;
    }
  | { op: "add_edge"; task_id: string; depends_on: string }
  | { op: "remove_edge"; task_id: string; depends_on: string };
export type Task = S["Task"];
export type TaskStatus = NonNullable<Task["status"]>;
export type TaskLogEntry = S["TaskLogEntry"];
export type SkillInfo = S["SkillInfo"];
export type GoalKindInfo = S["GoalKindInfo"];
export type SectionData = S["SectionData"];
export type SectionsOut = S["SectionsOut"];
export type DeltaCell = S["DeltaCell"];
export type CellOut = S["CellOut"];
export type Located = S["Located"];
export type ReservationOut = S["ReservationOut"];
export type RegistryEntry = S["RegistryEntry"];
export type ProfileInfo = S["ProfileInfo"];
export type ContentStatus = S["ContentStatus"];
export type SnapshotInfo = S["SnapshotInfo"];
export type ReportEntry = S["ReportEntry"];
export type ModInfo = S["ModInfo"];
export type ItemInfo = S["ItemInfo"];
export type ItemDetail = S["ItemDetail"];
export type BlockInfo = S["BlockInfo"];
export type Recipe = S["Recipe"];
export type Ingredient = S["Ingredient"];
export type ProgressionNode = S["ProgressionNode"];
export type NodeStatus = S["NodeStatus"];
export type MachineType = S["MachineType"];
export type ProcessType = S["ProcessType"];
export type Machine = S["Machine"];
export type MachineIn = S["MachineIn"];
export type ProductionPlan = S["ProductionPlan"];
export type PlanStep = S["PlanStep"];
export type BlueprintMeta = S["BlueprintMeta"];
export type BlueprintBlocks = S["BlueprintBlocks"];
export type Placement = S["Placement"];
export type Preview = S["Preview"];
export type PaletteReport = S["PaletteReport"];
export type Rotation = S["Rotation"];
export type Mirror = S["Mirror"];
export type SimRun = S["SimRun"];
export type LiveSim = S["LiveSim"];
export type PluginStatus = S["PluginStatus"];
export type SettingsView = S["SettingsView"];
export type SettingsPatch = S["SettingsPatch"];
export type Health = S["Health"];
export type LlmStatus = S["LlmStatus"];
export type ChatMessage = S["ChatMessage"];
export type ChatResult = S["ChatResult"];
export type PlanResult = S["PlanResult"];
export type Proposal = S["Proposal"];
export type ExecOut = S["ExecOut"];
export type LogEntry = S["LogEntry"];
export type ImportProgress = S["ImportProgress"];
export type TaskUpdated = S["TaskUpdated"];
export type TaskProgressed = S["TaskProgressed"];
export type GraphUpdated = S["GraphUpdated"];
export type TurtleCommand = S["TurtleCommand"];

/** `[name, state]` pairs of a section palette. */
export type PaletteEntry = [string, Record<string, string>];

/** Render descriptors by block, then block-state key (see `POST /api/content/render`). */
export type RenderDescriptors = Record<string, Record<string, RenderDescriptor>>;

export interface RenderFace {
  texture: string;
  /** Tint index; -1 for none. */
  tint?: number;
  cull?: string | null;
}

export type RenderDescriptor =
  | { kind: "cube"; faces: Record<string, RenderFace>; x?: number; y?: number }
  | { kind: "cross"; texture: string | null; tint?: boolean }
  | { kind: "slab" | "stairs" | "pane" | "fence"; variant?: string; textures?: Record<string, string>; bbox?: number[] | null }
  | { kind: "other"; particle?: string | null; bbox?: number[] | null; missing?: boolean }
  | { kind: "multipart"; parts: { when: unknown; descriptor: RenderDescriptor }[] };

export interface AtlasIndex {
  pages: number;
  size: number;
  textures: Record<string, { page: number; x: number; y: number; w: number; h: number; frames?: number }>;
}
