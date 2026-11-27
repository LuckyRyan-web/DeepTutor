import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeAll, describe, expect, it, vi } from "vitest";

import { CrossReviewCard } from "@/components/space/learning/CrossReviewCard";
import { ModuleOutline } from "@/components/space/learning/ModuleOutline";
import { TopicAtlas } from "@/components/space/learning/TopicAtlas";
import { TutorExamCard } from "@/components/space/learning/TutorExamCard";
import { TutorGateResultCard } from "@/components/space/learning/TutorGateResultCard";
import {
  buildDagLayout,
  TutorKnowledgeMap,
} from "@/components/space/learning/TutorKnowledgeMap";
import {
  sanitizeInlineSvg,
  TutorNoteCard,
} from "@/components/space/learning/TutorNoteCard";
import { TutorVerifyBar } from "@/components/space/learning/TutorVerifyBar";
import { TutorDiagnosePanel } from "@/components/space/learning/TutorDiagnosePanel";
import { initI18n } from "@/i18n/init";
import * as learningApi from "@/lib/learning-api";
import type { MasteryMap, MasteryTopic } from "@/lib/learning-api";
import * as asyncJobsApi from "@/lib/async-jobs-api";
import * as tutorApi from "@/lib/tutor-api";
import type { CrossReviewItem, TutorExam, VerifyResult } from "@/lib/tutor-api";
import {
  parseTutorCommand,
  stripTutorStatusLine,
  wantsFormalExam,
} from "@/lib/tutor-commands";

beforeAll(async () => {
  await initI18n("en").changeLanguage("en");
});

function makeExam(overrides: Partial<TutorExam> = {}): TutorExam {
  return {
    exam_id: "exam-1",
    path_id: "path-1",
    kp_id: "kp-1",
    kp_name: "Bayes Theorem",
    skill_kind: "concept",
    session_id: "sess-1",
    status: "open",
    questions: [
      { type: "recall", q: "Explain prior vs posterior." },
      { type: "transfer", q: "Apply Bayes to spam filtering." },
      { type: "discriminate", q: "How does likelihood differ from posterior?" },
    ],
    answers: ["", "", ""],
    attachments: [],
    dims: {},
    score: null,
    passed: null,
    gaps: [],
    strengths: [],
    evidence: "",
    reason: "",
    judge_label: "Independent Examiner",
    threshold: 80,
    floor: 60,
    attempts: 1,
    escalate: false,
    next: null,
    created_at: 1000,
    graded_at: null,
    ...overrides,
  };
}

describe("tutor-commands", () => {
  it("parses slash commands and formal exam intent phrases", () => {
    expect(parseTutorCommand("/explain parcel locker")).toEqual({
      cmd: expect.objectContaining({ id: "explain", kind: "turn" }),
      args: "parcel locker",
    });
    expect(parseTutorCommand("/roadmap")).toEqual({
      cmd: expect.objectContaining({ id: "roadmap", kind: "client" }),
      args: "",
    });
    expect(parseTutorCommand("/unknown")).toBeNull();

    expect(wantsFormalExam("考我")).toBe(true);
    expect(wantsFormalExam("好的，那现在就开考吧！")).toBe(true);
    expect(wantsFormalExam("Test me")).toBe(true);
    expect(wantsFormalExam("Why is prior important?")).toBe(false);
  });

  it("strips the leading node status line without touching body paragraphs", () => {
    expect(
      stripTutorStatusLine("[节点：贝叶斯公式｜阶段：示例｜轮数：2]\n\n核心直觉是先验更新。"),
    ).toBe("核心直觉是先验更新。");
    expect(
      stripTutorStatusLine("**[Node: Bayes | Stage: worked | Turns: 1]**\nUpdated belief."),
    ).toBe("Updated belief.");
  });
});

describe("TutorExamCard", () => {
  it("switches across 3 question tabs, warns on skill transfer, and submits answers", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    render(
      <TutorExamCard
        exam={makeExam({ skill_kind: "skill" })}
        onSubmit={onSubmit}
      />,
    );

    const submitBtn = screen.getByRole("button", { name: "Submit exam" });
    expect(submitBtn).toBeDisabled();

    await user.type(screen.getByRole("textbox"), "Prior updates with evidence.");
    await user.click(screen.getByRole("button", { name: /Q2 transfer/ }));
    expect(
      screen.getByText(/This is a skill artifact task:/),
    ).toBeInTheDocument();

    await user.type(screen.getByRole("textbox"), "P(spam|word) code pipeline.");
    await user.click(screen.getByRole("button", { name: /Q3 discriminate/ }));
    await user.type(screen.getByRole("textbox"), "Likelihood conditions on hypothesis.");

    expect(submitBtn).toBeEnabled();
    await user.click(submitBtn);
    expect(onSubmit).toHaveBeenCalledWith(
      [
        "Prior updates with evidence.",
        "P(spam|word) code pipeline.",
        "Likelihood conditions on hypothesis.",
      ],
      [],
    );
  });

  it("allows discarding an open exam", async () => {
    const user = userEvent.setup();
    const onDiscard = vi.fn();
    render(
      <TutorExamCard
        exam={makeExam()}
        onSubmit={vi.fn()}
        onDiscard={onDiscard}
      />,
    );
    await user.click(screen.getByRole("button", { name: "Discard exam" }));
    expect(onDiscard).toHaveBeenCalledTimes(1);
  });
});

describe("TutorGateResultCard", () => {
  it("renders pass state and continuation action", async () => {
    const user = userEvent.setup();
    const onNextNode = vi.fn();
    render(
      <TutorGateResultCard
        exam={makeExam({
          status: "graded",
          score: 88,
          passed: true,
          dims: { accuracy: 90, depth: 85, transfer: 88, discrimination: 89 },
          strengths: ["Clear conditioning direction"],
        })}
        onNextNode={onNextNode}
      />,
    );

    expect(screen.getByText("Gate cleared · 88 pts")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Continue to next node" }));
    expect(onNextNode).toHaveBeenCalledTimes(1);
  });

  it("shows 3-fail escalation controls and remediation callbacks when failed", async () => {
    const user = userEvent.setup();
    const onRemediate = vi.fn();
    const onDeferNode = vi.fn();
    const onSplitInOutline = vi.fn();
    const onReviewPrereq = vi.fn();
    render(
      <TutorGateResultCard
        exam={makeExam({
          status: "graded",
          score: 68,
          passed: false,
          escalate: true,
          attempts: 3,
          dims: { accuracy: 80, depth: 75, transfer: 55, discrimination: 62 },
          gaps: ["Confused P(A|B) with P(B|A)"],
        })}
        onRemediate={onRemediate}
        onDeferNode={onDeferNode}
        onSplitInOutline={onSplitInOutline}
        onReviewPrereq={onReviewPrereq}
      />,
    );

    expect(
      screen.getByText(/Failed 3\+ attempts on this node/),
    ).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Split node in outline" }));
    await user.click(screen.getByRole("button", { name: "Review prerequisites" }));
    await user.click(screen.getByRole("button", { name: "Defer node" }));
    await user.click(screen.getByRole("button", { name: "Re-teach these gaps" }));

    expect(onSplitInOutline).toHaveBeenCalledTimes(1);
    expect(onReviewPrereq).toHaveBeenCalledTimes(1);
    expect(onDeferNode).toHaveBeenCalledTimes(1);
    expect(onRemediate).toHaveBeenCalledWith(["Confused P(A|B) with P(B|A)"]);
  });
});

describe("TutorVerifyBar", () => {
  it("triggers verification and surfaces contradicted + collapsible details", async () => {
    const user = userEvent.setup();
    const onVerify = vi.fn();
    const { rerender } = render(<TutorVerifyBar onVerify={onVerify} />);

    await user.click(screen.getByRole("button", { name: "Fact-check reply" }));
    expect(onVerify).toHaveBeenCalledTimes(1);

    const result: VerifyResult = {
      message_key: "m1",
      judge: "Verify LLM",
      summary: {
        counts: { supported: 1, unsupported: 1, contradicted: 1, disputed: 0 },
        level: "bad",
      },
      claims: [
        {
          text: "Bayes theorem requires Gaussian priors.",
          verdict: "contradicted",
          quote: "Prior distributions can be arbitrary.",
          fix: "Remove the Gaussian assumption.",
        },
        {
          text: "Used often in A/B testing.",
          verdict: "unsupported",
          quote: "",
          fix: "Not covered in chapter 1.",
        },
      ],
    };

    rerender(<TutorVerifyBar result={result} onVerify={onVerify} />);
    expect(screen.getByText("Conflicts with source")).toBeInTheDocument();
    expect(screen.getByText("Bayes theorem requires Gaussian priors.")).toBeInTheDocument();

    expect(screen.queryByText("Used often in A/B testing.")).toBeNull();
    await user.click(
      screen.getByRole("button", {
        name: /Verified \(1 backed · 1 supplement · 1 conflict\)/,
      }),
    );
    expect(screen.getByText("Used often in A/B testing.")).toBeInTheDocument();
  });

  it("shows AsyncJobView with cancel while verify job is running", async () => {
    const user = userEvent.setup();
    const onCancel = vi.fn();
    const activeJob: asyncJobsApi.AsyncJob = {
      job_id: "job-verify",
      scope_key: "tutor:verify:path-1:m1",
      kind: "tutor_verify",
      status: "running",
      stage: "llm_verify",
      progress_meta: {},
      result: null,
      error: "",
      owner_user_id: "u1",
      created_at: Math.floor(Date.now() / 1000),
      updated_at: Math.floor(Date.now() / 1000),
      finished_at: null,
    };
    render(
      <TutorVerifyBar
        onVerify={vi.fn()}
        activeJob={activeJob}
        onCancel={onCancel}
        cancelling={false}
      />,
    );
    expect(screen.getByText(/Fact-checking reply/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Cancel task/i }));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });
});

describe("TutorKnowledgeMap", () => {
  const sampleMap: MasteryMap = {
    name: "Probability DAG",
    pedagogy_mode: "socratic_tutor",
    focused_kp_id: "kp-2",
    counts: { mastered: 1, learning: 1, new: 1, total: 3 },
    due_reviews: 0,
    complete: false,
    modules: [
      {
        id: "m1",
        name: "Core",
        objective: "Core objective",
        order: 1,
        mastered: 1,
        total: 3,
        knowledge_points: [
          {
            id: "kp-1",
            name: "Conditional Probability",
            type: "concept",
            skill_kind: "concept",
            prerequisite_ids: [],
            topic_source_ids: [],
            status: "mastered",
            unlocked: true,
            mastery: 1,
            mastery_source: "system",
            override_note: "",
          },
          {
            id: "kp-2",
            name: "Bayes Update",
            type: "procedure",
            skill_kind: "skill",
            prerequisite_ids: ["kp-1"],
            topic_source_ids: [],
            status: "learning",
            unlocked: true,
            mastery: 0.4,
            mastery_source: "",
            override_note: "",
          },
          {
            id: "kp-3",
            name: "Hierarchical Models",
            type: "concept",
            skill_kind: "concept",
            prerequisite_ids: ["kp-2"],
            topic_source_ids: [],
            status: "new",
            unlocked: false,
            mastery: 0,
            mastery_source: "",
            override_note: "",
          },
        ],
      },
    ],
  };

  it("computes longest-path DAG layers and gates clicks on locked nodes", async () => {
    const layout = buildDagLayout(sampleMap);
    expect(layout.nodes.find((n) => n.kp.id === "kp-1")?.layer).toBe(0);
    expect(layout.nodes.find((n) => n.kp.id === "kp-2")?.layer).toBe(1);
    expect(layout.nodes.find((n) => n.kp.id === "kp-3")?.layer).toBe(2);
    expect(layout.edges).toHaveLength(2);

    const onSelectNode = vi.fn();
    render(<TutorKnowledgeMap map={sampleMap} onSelectNode={onSelectNode} />);

    const lockedBtn = screen.getByRole("button", { name: /Hierarchical Models/ });
    const unlockedBtn = screen.getByRole("button", { name: /Bayes Update/ });
    expect(lockedBtn).toBeDisabled();
    expect(unlockedBtn).toBeEnabled();

    fireEvent.click(unlockedBtn);
    expect(onSelectNode).toHaveBeenCalledWith("kp-2");
  });
});

describe("TutorNoteCard", () => {
  it("shows AsyncJobView with cancel while note job is running", async () => {
    const user = userEvent.setup();
    const onCancel = vi.fn();
    const activeJob: asyncJobsApi.AsyncJob = {
      job_id: "job-note",
      scope_key: "tutor:note:path-1:kp-1",
      kind: "tutor_note",
      status: "running",
      stage: "llm_note",
      progress_meta: {},
      result: null,
      error: "",
      owner_user_id: "u1",
      created_at: Math.floor(Date.now() / 1000),
      updated_at: Math.floor(Date.now() / 1000),
      finished_at: null,
    };
    render(
      <TutorNoteCard
        entry={{
          kp_id: "kp-1",
          kp_name: "Bayes Theorem",
          module_name: "Foundations",
          brief: "Posterior update",
          score: null,
          updated_at: 0,
          note: null,
        }}
        activeJob={activeJob}
        onCancel={onCancel}
        cancelling={false}
      />,
    );
    expect(screen.getByText(/Generating study note/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Cancel task/i }));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });

  it("shows misconception callout when non-null and omits it when null", () => {
    const { rerender } = render(
      <TutorNoteCard
        entry={{
          kp_id: "kp-1",
          kp_name: "Bayes Theorem",
          module_name: "Foundations",
          brief: "Posterior update",
          score: 91,
          updated_at: 1000,
          note: {
            headline: "Flip conditionality with base rates",
            points: [{ t: "Normalizer", d: "Sums over all hypotheses" }],
            diagram: null,
            misconception: {
              had: "Ignored base rate",
              why: "Equal prior assumption fails for rare events",
              fix: "Multiply likelihood by prevalence first",
            },
            boundary: ["Requires mutually exclusive hypotheses"],
            recall: "Why can 99% accuracy still yield <50% PPV?",
          },
        }}
      />,
    );

    expect(screen.getByTestId("tutor-note-misconception")).toBeInTheDocument();
    expect(screen.getByText("Ignored base rate")).toBeInTheDocument();

    rerender(
      <TutorNoteCard
        entry={{
          kp_id: "kp-1",
          kp_name: "Bayes Theorem",
          module_name: "Foundations",
          brief: "Posterior update",
          score: 96,
          updated_at: 1000,
          note: {
            headline: "Flip conditionality cleanly",
            points: [],
            diagram: null,
            misconception: null,
            boundary: [],
            recall: "",
          },
        }}
      />,
    );

    expect(screen.queryByTestId("tutor-note-misconception")).toBeNull();
  });

  it("sanitizes unsafe script/handler content from inline SVG diagrams", () => {
    const sanitized = sanitizeInlineSvg(
      '<svg viewBox="0 0 100 50" onload="alert(1)"><script>evil()</script><rect width="10" height="10"/></svg>',
    );
    expect(sanitized).not.toBeNull();
    expect(sanitized).not.toContain("<script");
    expect(sanitized).not.toContain("onload");
    expect(sanitized).toContain("<rect");
  });
});

describe("CrossReviewCard", () => {
  it("renders dual scores and unbridged 70-cap badge", () => {
    const item: CrossReviewItem = {
      cross_id: "cross-1",
      question: "Connect entropy to KL divergence.",
      status: "done",
      answer: "Entropy is self-uncertainty; KL measures distribution mismatch.",
      nodes: [
        { path_id: "p1", path_name: "Info Theory", kp_id: "k1", kp_name: "Entropy" },
        { path_id: "p2", path_name: "ML Math", kp_id: "k2", kp_name: "KL Divergence" },
      ],
      result: {
        scores: { a: 70, b: 68 },
        bridged: false,
        feedback: "Defined each separately without deriving KL = H(P,Q) - H(P).",
        recall: "Express KL in terms of cross-entropy.",
      },
      created_at: 1000,
      graded_at: 2000,
    };

    render(<CrossReviewCard item={item} />);
    expect(
      screen.getByText("Not bridged (score capped at 70)"),
    ).toBeInTheDocument();
    expect(screen.getByText("70 / 100")).toBeInTheDocument();
    expect(screen.getByText("68 / 100")).toBeInTheDocument();
  });
});

function makeTopic(mode: "standard" | "socratic_tutor"): MasteryTopic {
  return {
    path_id: `path-${mode}`,
    name: mode === "socratic_tutor" ? "HTTP Cache" : "Linear Algebra",
    pedagogy_mode: mode,
    metadata: {
      path_id: `path-${mode}`,
      goal: "Learn well",
      description: "",
      emoji: "🧭",
      map_seed: 1,
      pedagogy_mode: mode,
      status: "active",
      created_at: 1000,
      updated_at: 1000,
    },
    sources: [],
    path_revision: 1,
    next: {
      action: "teach",
      knowledge_point_id: "kp-1",
      knowledge_point_name: "Core Node",
      knowledge_point_type: "concept",
      status: "new",
      gate: "4dim",
      mastery: 0,
      threshold: 0.8,
      reason: "Next",
      forgetting_risk: 0,
      pending_prompt: "",
      session_id: "",
    },
    map: {
      name: "Map",
      pedagogy_mode: mode,
      counts: { mastered: 0, learning: 0, new: 1, total: 1 },
      due_reviews: 0,
      complete: false,
      modules: [
        {
          id: "m1",
          name: "Module 1",
          objective: "Understand basics",
          order: 1,
          mastered: 0,
          total: 1,
          knowledge_points: [
            {
              id: "kp-1",
              name: "Core Node",
              type: "concept",
              prerequisite_ids: [],
              topic_source_ids: [],
              status: "new",
              unlocked: true,
              mastery: 0,
              mastery_source: "",
              override_note: "",
            },
          ],
        },
      ],
    },
    reviews: [],
    learner_profile: null,
    session_count: 0,
    updated_at: 1000,
  };
}

describe("P0/P1 gate and visibility guards", () => {
  it("hides manual learner mastery override on socratic_tutor paths in ModuleOutline", async () => {
    vi.spyOn(learningApi, "fetchObjectiveReport").mockResolvedValue({
      id: "kp-1",
      name: "Core Node",
      type: "concept",
      module_name: "Module 1",
      status: "new",
      gate: "quantitative",
      mastered: false,
      assessed_mastered: false,
      mastery_source: "",
      override_note: "",
      mastery: 0,
      threshold: 0.8,
      attempts: [],
      correct_count: 0,
      explanation: "",
      review: null,
      errors: [],
    });

    const user = userEvent.setup();
    const { rerender } = render(
      <ModuleOutline
        topic={makeTopic("socratic_tutor")}
        revision={1}
        selectedId="kp-1"
        zh={false}
        onSelect={vi.fn()}
        onOverride={vi.fn(async () => {})}
      />,
    );

    await waitFor(() => {
      expect(
        screen.getByText(/Private Tutor mode requires passing the independent 3-question 4-dim exam/),
      ).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /I already know this/ })).toBeNull();

    rerender(
      <ModuleOutline
        topic={makeTopic("standard")}
        revision={1}
        selectedId="kp-1"
        zh={false}
        onSelect={vi.fn()}
        onOverride={vi.fn(async () => {})}
      />,
    );
    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: /I already know this/ }),
      ).toBeInTheDocument();
    });
    await user.click(screen.getByRole("button", { name: /I already know this/ }));
    expect(screen.getByRole("button", { name: "Confirm mastery" })).toBeInTheDocument();
  });

  it("shows Review & Archive link in TopicAtlas only when a socratic_tutor topic exists", () => {
    const { rerender } = render(
      <TopicAtlas
        topics={[makeTopic("standard")]}
        loading={false}
        error={null}
        onCreate={vi.fn()}
        onRetry={vi.fn()}
      />,
    );
    expect(screen.queryByRole("link", { name: /Review & Archive/ })).toBeNull();

    rerender(
      <TopicAtlas
        topics={[makeTopic("standard"), makeTopic("socratic_tutor")]}
        loading={false}
        error={null}
        onCreate={vi.fn()}
        onRetry={vi.fn()}
      />,
    );
    expect(screen.getByRole("link", { name: /Review & Archive/ })).toBeInTheDocument();
  });

  it("deduplicates duplicate diagnosis options in TutorDiagnosePanel", async () => {
    vi.spyOn(asyncJobsApi, "fetchActiveJob").mockResolvedValue(null);
    const fetchSpy = vi
      .spyOn(tutorApi, "fetchTutorDiagnosis")
      .mockResolvedValue({
        diagnosis: {
          diag_id: "diag-dup",
          path_id: "path-1",
          status: "diagnosing",
          rounds: [],
          pending_ask: [
            {
              dim: "Architecture",
              q: "Why divide by sqrt(d_k)?",
              options: ["Variance control", "不太清楚", "不太清楚"],
            },
          ],
          profile: {
            level: "",
            evidence: [],
            known: [],
            gaps: [],
            goal: "",
            suggestNodes: 6,
          },
          created_at: 1000,
          updated_at: 1000,
        },
        active_job: null,
      });

    render(<TutorDiagnosePanel pathId="path-1" onRoadmapBuilt={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByText("Why divide by sqrt(d_k)?")).toBeInTheDocument();
    });
    expect(screen.getAllByRole("button", { name: "不太清楚" })).toHaveLength(1);
    fetchSpy.mockRestore();
  });

  it("resumes tutor roadmap build loading after refresh via active_job", async () => {
    const activeJob = {
      job_id: "job-refresh",
      scope_key: "tutor:diagnose_build:path-1",
      kind: "tutor_diagnose_build",
      status: "running" as const,
      stage: "llm_roadmap",
      progress_meta: {},
      result: null,
      error: "",
      owner_user_id: "u1",
      created_at: Math.floor(Date.now() / 1000) - 30,
      updated_at: Math.floor(Date.now() / 1000),
      finished_at: null,
    };
    vi.spyOn(asyncJobsApi, "fetchActiveJob").mockImplementation(
      async (scopeKey: string) =>
        scopeKey === "tutor:diagnose_build:path-1" ? activeJob : null,
    );
    vi.spyOn(tutorApi, "fetchTutorDiagnosis").mockResolvedValue({
      diagnosis: {
        diag_id: "diag-ready",
        path_id: "path-1",
        status: "ready",
        rounds: [],
        pending_ask: [],
        profile: {
          level: "Intermediate",
          evidence: [],
          known: ["basics"],
          gaps: ["advanced"],
          goal: "exam",
          suggestNodes: 6,
        },
        created_at: 1000,
        updated_at: 1000,
      },
      active_job: activeJob,
    });

    render(<TutorDiagnosePanel pathId="path-1" onRoadmapBuilt={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByRole("status")).toBeInTheDocument();
      expect(screen.getByText(/Building Personalized DAG Roadmap/i)).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /Cancel task/i })).toBeInTheDocument();
    });
  });

  it("starts async roadmap build and cancels from TutorDiagnosePanel", async () => {
    const onRoadmapBuilt = vi.fn();
    const runningJob = {
      job_id: "job-build",
      scope_key: "tutor:diagnose_build:path-1",
      kind: "tutor_diagnose_build",
      status: "running" as const,
      stage: "commit",
      progress_meta: {},
      result: null,
      error: "",
      owner_user_id: "u1",
      created_at: Math.floor(Date.now() / 1000),
      updated_at: Math.floor(Date.now() / 1000),
      finished_at: null,
    };
    const cancelledJob = { ...runningJob, status: "cancelled" as const, finished_at: Math.floor(Date.now() / 1000) };

    vi.spyOn(asyncJobsApi, "fetchActiveJob").mockResolvedValue(null);
    vi.spyOn(tutorApi, "fetchTutorDiagnosis").mockResolvedValue({
      diagnosis: {
        diag_id: "diag-ready",
        path_id: "path-1",
        status: "ready",
        rounds: [],
        pending_ask: [],
        profile: {
          level: "Intermediate",
          evidence: [],
          known: [],
          gaps: [],
          goal: "",
          suggestNodes: 6,
        },
        created_at: 1000,
        updated_at: 1000,
      },
      active_job: null,
    });
    vi.spyOn(tutorApi, "buildTutorRoadmap").mockResolvedValue({ job: runningJob });
    vi.spyOn(asyncJobsApi, "fetchJob").mockResolvedValue(runningJob);
    const cancelSpy = vi
      .spyOn(asyncJobsApi, "cancelAsyncJob")
      .mockResolvedValue(cancelledJob);

    const user = userEvent.setup();
    render(<TutorDiagnosePanel pathId="path-1" onRoadmapBuilt={onRoadmapBuilt} />);

    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: /Build Personalized DAG Roadmap/i }),
      ).toBeInTheDocument();
    });
    await user.click(
      screen.getByRole("button", { name: /Build Personalized DAG Roadmap/i }),
    );

    await waitFor(() => {
      expect(screen.getByRole("status")).toBeInTheDocument();
    });

    await user.click(screen.getByRole("button", { name: /Cancel task/i }));

    await waitFor(() => {
      expect(cancelSpy).toHaveBeenCalledWith("job-build");
      expect(screen.getByText(/Roadmap generation was cancelled/i)).toBeInTheDocument();
    });
    expect(onRoadmapBuilt).not.toHaveBeenCalled();
  });
});
