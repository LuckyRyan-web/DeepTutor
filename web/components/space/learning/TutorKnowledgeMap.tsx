"use client";

import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { CheckCircle2, Clock, Lock, Sparkles } from "lucide-react";

import type { MapKnowledgePoint, MasteryMap } from "@/lib/learning-api";

export interface FlattenedDagNode {
  kp: MapKnowledgePoint;
  moduleName: string;
  layer: number;
  row: number;
  x: number;
  y: number;
}

const CARD_W = 228;
const CARD_H = 112;
const COL_GAP = 64;
const ROW_GAP = 22;
const PAD_X = 24;
const PAD_Y = 24;

/**
 * Pure SVG longest-path DAG layout matching the Private Tutor knowledge map:
 * computes cycle-safe longest prerequisite depth per node, lays out layers left-to-right,
 * and connects prerequisite edges with cubic Bezier curves.
 */
export function buildDagLayout(map: MasteryMap): {
  nodes: FlattenedDagNode[];
  edges: Array<{
    fromId: string;
    toId: string;
    x1: number;
    y1: number;
    x2: number;
    y2: number;
    satisfied: boolean;
  }>;
  width: number;
  height: number;
} {
  const flat: Array<{ kp: MapKnowledgePoint; moduleName: string }> = [];
  const kpById = new Map<string, MapKnowledgePoint>();
  for (const mod of map.modules ?? []) {
    for (const kp of mod.knowledge_points ?? []) {
      flat.push({ kp, moduleName: mod.name });
      kpById.set(kp.id, kp);
    }
  }
  if (flat.length === 0) {
    return { nodes: [], edges: [], width: 480, height: 220 };
  }

  const memo = new Map<string, number>();
  const visiting = new Set<string>();
  const layerOf = (id: string): number => {
    if (memo.has(id)) return memo.get(id)!;
    if (visiting.has(id)) return 0;
    visiting.add(id);
    const kp = kpById.get(id);
    const prereqs = (kp?.prerequisite_ids ?? []).filter((pid) => kpById.has(pid));
    const depth =
      prereqs.length === 0
        ? 0
        : Math.max(...prereqs.map((pid) => layerOf(pid) + 1));
    visiting.delete(id);
    memo.set(id, depth);
    return depth;
  };

  const buckets = new Map<number, Array<{ kp: MapKnowledgePoint; moduleName: string }>>();
  let maxLayer = 0;
  for (const item of flat) {
    const l = layerOf(item.kp.id);
    maxLayer = Math.max(maxLayer, l);
    const arr = buckets.get(l) ?? [];
    arr.push(item);
    buckets.set(l, arr);
  }

  const nodes: FlattenedDagNode[] = [];
  const nodeById = new Map<string, FlattenedDagNode>();
  let maxRows = 1;
  for (let layer = 0; layer <= maxLayer; layer++) {
    const items = buckets.get(layer) ?? [];
    maxRows = Math.max(maxRows, items.length);
    items.forEach((item, row) => {
      const x = PAD_X + layer * (CARD_W + COL_GAP);
      const y = PAD_Y + row * (CARD_H + ROW_GAP);
      const node: FlattenedDagNode = {
        kp: item.kp,
        moduleName: item.moduleName,
        layer,
        row,
        x,
        y,
      };
      nodes.push(node);
      nodeById.set(item.kp.id, node);
    });
  }

  const edges: Array<{
    fromId: string;
    toId: string;
    x1: number;
    y1: number;
    x2: number;
    y2: number;
    satisfied: boolean;
  }> = [];

  for (const node of nodes) {
    for (const pid of node.kp.prerequisite_ids ?? []) {
      const parent = nodeById.get(pid);
      if (!parent) continue;
      edges.push({
        fromId: pid,
        toId: node.kp.id,
        x1: parent.x + CARD_W,
        y1: parent.y + CARD_H / 2,
        x2: node.x,
        y2: node.y + CARD_H / 2,
        satisfied: parent.kp.status === "mastered",
      });
    }
  }

  const width = PAD_X * 2 + (maxLayer + 1) * CARD_W + maxLayer * COL_GAP;
  const height = PAD_Y * 2 + maxRows * CARD_H + Math.max(0, maxRows - 1) * ROW_GAP;
  return { nodes, edges, width, height };
}

export function TutorKnowledgeMap({
  map,
  activeKpId,
  onSelectNode,
}: {
  map: MasteryMap;
  activeKpId?: string | null;
  onSelectNode?: (kpId: string) => void;
}) {
  const { t } = useTranslation();
  const layout = useMemo(() => buildDagLayout(map), [map]);

  if (layout.nodes.length === 0) {
    return (
      <div className="rounded-xl border border-dashed border-[var(--border)] p-6 text-center text-xs text-[var(--muted-foreground)]">
        {t("No knowledge points mapped yet.")}
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--muted-foreground)]">
        <div className="flex flex-wrap items-center gap-3">
          <span className="inline-flex items-center gap-1">
            <span className="h-2.5 w-2.5 rounded-full bg-emerald-500" />
            {t("Mastered")}
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-2.5 w-2.5 rounded-full bg-[var(--primary)]" />
            {t("Unlocked / In progress")}
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-2.5 w-2.5 rounded-full bg-amber-500" />
            {t("Deferred (review later)")}
          </span>
          <span className="inline-flex items-center gap-1">
            <span className="h-2.5 w-2.5 rounded-full bg-[var(--muted-foreground)]/40" />
            {t("Locked (prerequisites pending)")}
          </span>
        </div>
        <span>
          {t("Solid edge: prerequisite passed · Dashed edge: prerequisite pending")}
        </span>
      </div>

      <div className="overflow-x-auto rounded-2xl border border-[var(--border)] bg-[var(--background)]/70">
        <div
          className="relative"
          style={{ width: layout.width, height: layout.height }}
        >
          <svg
            aria-label={t("Knowledge DAG Map")}
            width={layout.width}
            height={layout.height}
            className="pointer-events-none absolute inset-0"
          >
            {layout.edges.map((edge) => {
              const dx = Math.max(28, (edge.x2 - edge.x1) * 0.5);
              const d = `M ${edge.x1} ${edge.y1} C ${edge.x1 + dx} ${edge.y1}, ${edge.x2 - dx} ${edge.y2}, ${edge.x2} ${edge.y2}`;
              return (
                <path
                  key={`${edge.fromId}->${edge.toId}`}
                  d={d}
                  fill="none"
                  stroke={
                    edge.satisfied
                      ? "rgb(16 185 129 / 0.65)"
                      : "currentColor"
                  }
                  strokeWidth={edge.satisfied ? 2 : 1.5}
                  strokeDasharray={edge.satisfied ? undefined : "5 4"}
                  className={
                    edge.satisfied ? "" : "text-[var(--muted-foreground)]/45"
                  }
                />
              );
            })}
          </svg>

          {layout.nodes.map(({ kp, moduleName, x, y }) => {
            const unlocked = kp.unlocked !== false;
            const mastered = kp.status === "mastered";
            const deferred = Boolean(kp.deferred);
            const focused = (activeKpId ?? map.focused_kp_id) === kp.id;
            const score = kp.tutor_state?.latest_score;
            const diagArea = kp.tutor_state?.diag_area;

            let borderCls = "border-[var(--border)] bg-[var(--card)]";
            if (!unlocked) {
              borderCls =
                "border-[var(--border)] bg-[var(--muted)]/50 opacity-70";
            } else if (focused) {
              borderCls =
                "border-[var(--primary)] bg-[var(--primary)]/[0.06] ring-2 ring-[var(--primary)]/20";
            } else if (mastered) {
              borderCls =
                "border-emerald-500/45 bg-emerald-500/[0.05]";
            } else if (deferred) {
              borderCls =
                "border-amber-500/40 bg-amber-500/[0.05]";
            }

            return (
              <button
                key={kp.id}
                type="button"
                disabled={!unlocked || !onSelectNode}
                onClick={() => unlocked && onSelectNode?.(kp.id)}
                data-kp-id={kp.id}
                data-unlocked={unlocked ? "true" : "false"}
                style={{ left: x, top: y, width: CARD_W, height: CARD_H }}
                className={`absolute flex flex-col justify-between rounded-xl border p-3 text-left transition ${borderCls} ${
                  unlocked && onSelectNode
                    ? "cursor-pointer hover:border-[var(--primary)]/70"
                    : "cursor-default"
                }`}
              >
                <div className="flex items-start justify-between gap-1.5">
                  <div className="min-w-0">
                    <div className="truncate text-[10px] text-[var(--muted-foreground)]">
                      {moduleName}
                    </div>
                    <div className="line-clamp-2 text-xs font-semibold leading-snug text-[var(--foreground)]">
                      {kp.name}
                    </div>
                  </div>
                  <span className="shrink-0">
                    {!unlocked ? (
                      <Lock className="h-3.5 w-3.5 text-[var(--muted-foreground)]" />
                    ) : mastered ? (
                      <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
                    ) : deferred ? (
                      <Clock className="h-3.5 w-3.5 text-amber-600 dark:text-amber-400" />
                    ) : (
                      <Sparkles className="h-3.5 w-3.5 text-[var(--primary)]" />
                    )}
                  </span>
                </div>

                {kp.brief && (
                  <p className="line-clamp-1 text-[10.5px] text-[var(--muted-foreground)]">
                    {kp.brief}
                  </p>
                )}

                <div className="flex items-center justify-between gap-1.5 text-[10px]">
                  <div className="flex items-center gap-1">
                    <span className="rounded bg-[var(--muted)] px-1.5 py-0.5 font-medium text-[var(--muted-foreground)]">
                      {kp.skill_kind === "skill" ? t("Skill") : t("Concept")}
                    </span>
                    {diagArea === "gap" && !mastered && (
                      <span className="rounded bg-amber-500/15 px-1.5 py-0.5 font-medium text-amber-700 dark:text-amber-300">
                        {t("Gap")}
                      </span>
                    )}
                  </div>
                  {score != null && (
                    <span className="font-semibold tabular-nums text-[var(--foreground)]">
                      {t("{{score}} pts", { score })}
                    </span>
                  )}
                </div>
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
