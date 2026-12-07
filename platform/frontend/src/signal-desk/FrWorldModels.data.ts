"use client";

/*
 * Standalone port of the FrWorldModels board dataset and copy from
 * @mehtama1234/signal-desk-ui:
 *   - src/boards/FrWorldModels.data.ts
 *   - src/boards/FrWorldModels.tsx
 *   - src/content/world-models-board-words.ts
 *
 * Types are inlined so this module has zero external package or cross-repo imports.
 */

export type StatusKind =
  | "public"
  | "company"
  | "reading"
  | "proposal"
  | "illustrative";

export const STATUS_LABELS: Record<StatusKind, string> = {
  public: "Public evidence",
  company: "Company report",
  reading: "Our reading",
  proposal: "Proposal",
  illustrative: "Illustrative",
};

/** One trend in the chain: its group, short and full names, its basic limit, and the evidence seen three ways. */
export interface ChainTrend {
  /** The group's key in `groups`. */
  g: string;
  short: string;
  title: string;
  /** The basic limit, in the source's plain words. */
  limit: string;
  q: string;
  plain: string;
  aca: string;
  lab: string;
  ind: string;
  shortcut: string;
  gap: string;
  dis: string;
  num: string;
  says: string;
  src: string;
  /** The number's tag. */
  nt: StatusKind;
}

/** One group of the chain, read left to right: its key, name, the line under it and how many tiles sit side by side. */
export interface ChainGroup {
  key: string;
  name: string;
  line: string;
  cols: 1 | 2;
}

/** A headline number; `up` edges it rust (a measured gain the source reports). */
export interface ChainFigure {
  v: string;
  t: string;
  up?: boolean;
}

export interface ChainText {
  kicker: string;
  title: string;
  titleEm: string;
  dek: string;
  tags: { kind: StatusKind; text: string }[];
  lead: string;
  para: string;
  figures: ChainFigure[];
  chainHead: string;
  chainAria: string;
  back: string;
  scaleNote: string;
  connectHead: string;
  connectText: string;
  colHeads: string[];
  connectNote: string;
  tableAria: string;
  care: string[];
  source: string;
}

export const WORLD_MODELS_BOARD = {
  answer: "1 · The plain answer",
  statsAria: "Four numbers to hold",
  chain: "2 · The chain · pick a trend",
  chainTag: "Grouping from the source",
  tileAria: (no: number, group: string, short: string, limit: string) =>
    `Trend ${no}, ${group}: ${short}. Limit: ${limit}`,
  inside: (group: string) => `3 · Inside the trend · ${group}`,
  limitChip: (limit: string) => `Limit · ${limit}`,
  namedTag: "Named in the source",
  plain: "What it does, in plain words",
  lensHead: "The evidence, seen three ways",
  lenses: ["Academia", "The labs", "Industry"] as const,
  shortcut: "The shortcut that fails",
  limitBox: (limit: string) => `The limit it runs into · ${limit}`,
  wrong: "What would show it wrong",
  wrongTag: "The source’s test",
  number: "One real number",
  source: (s: string) => `Source: ${s}`,
  connect: "4 · How the parts connect",
  limitCol: "Basic limit",
  care: "Read with care",
  pickTrend: "Pick a trend",
} as const;

export const FR_WORLD_MODELS_G = {
  a: "A · Mechanisms",
  b: "B · Systems in production",
  c: "C · Evaluation and cost",
} as const;

interface RawChainTrend extends Omit<ChainTrend, "nt"> {
  nt: string;
}

export const FR_WORLD_MODELS_T: RawChainTrend[] = [
  {
    g: "a",
    short: "Replan a few steps at a time",
    title: "Receding-horizon control with learned world models",
    limit: "feedback or delay",
    q: "How can a robot react to surprises in real time without solving every possible situation in advance?",
    plain:
      "Look a few steps ahead from where you are now and pick a short plan that respects every physical limit. Take only the first step, measure where you really landed, and plan again from there. To stay safe, every short plan must end in a buffer zone where another legal step always exists.",
    aca: "Control theory treats it as a short plan solved again at every tick, with a safe end zone so a next feasible plan always exists, and it checks the worst safety margin along the whole path, not just at the end.",
    lab: "Robotics and self-driving labs swap the hand-written physics inside the planner for learned world models and approximate safety filters, to keep replanning fast in many dimensions.",
    ind: "Chemical plants, industrial arms, drones and self-driving stacks use these controllers because hard limits can be enforced directly, but they wrap learned predictors in cautious fallback controllers when solve time or model error spikes.",
    shortcut:
      "Working out a full policy for every possible state in advance, or committing blindly to one fixed plan.",
    gap: "Exact safety grids stall past about five or six state dimensions, and learned models break the guarantee that a next legal plan exists. Fast planning in many dimensions and hard safety certificates do not yet meet.",
    dis: "If the controller keeps hitting dead-end plans or crossing safety lines even when it replans twice as often and the end zone is tightened, then a wrong model or an unmodelled disturbance, not delay, is what binds.",
    num: "5–6",
    says: "state dimensions past which exact safety-checking grids stall.",
    src: "Stanford AA203 optimal-control course, lecture 11.",
    nt: "Public evidence",
  },
  {
    g: "a",
    short: "Turn noise into a sharp choice",
    title: "Generative diffusion for robot and media control",
    limit: "information",
    q: "How can a computer make a crisp new picture or robot move from pure static, without averaging good choices into a bad one?",
    plain:
      "Spoil clean examples with known amounts of noise and train a learner to guess the noise that was added. To make something new, start from static and peel the guessed noise away step by step. Different random starts give different crisp results instead of one blurry blend.",
    aca: "Theory shows that adding scheduled noise turns a hard likelihood into a simple noise-guessing objective, and allows fixed, noise-free samplers (DDIM) that skip most steps.",
    lab: "Vision and robotics labs apply the same denoising to short chunks of robot actions, so one policy keeps several good ways of doing a task instead of averaging them into an unsafe one.",
    ind: "Media studios run sped-up diffusion models in production; robotics teams pilot diffusion policies in two-arm workcells and predict short action chunks to spread out the multi-step delay.",
    shortcut:
      "Predicting one clean output or one averaged robot move in a single pass, which blends two good options into one bad one.",
    gap: "Every extra refinement pass adds delay. Skipping steps and chunking actions narrow the gap, but the robot reacts less finely when the scene changes mid-chunk.",
    dis: "If a fast few-step sampler blends distinct good options into blurry averages, or never matches full-chain quality even with more steps, then the noise schedule or the conditioning lacks the information to keep those options apart.",
    num: "10×–50×",
    says: "fewer sampling steps when a trained model switches to a noise-free, step-skipping sampler.",
    src: "Stanford CME296 generative-models course, lecture 1.",
    nt: "Public evidence",
  },
  {
    g: "a",
    short: "Copying an expert drifts off course",
    title: "Compounding error and drift in imitation learning",
    limit: "sample support",
    q: "Why does a robot that copies an expert almost perfectly on recordings still drift off course when left on its own?",
    plain:
      "A flawless expert always stays on the centre path. The learner makes a tiny slip toward the edge, a place the expert never visited, so it has never seen how to recover. Each slip makes the next one bigger. Teaching it to recover from off-path spots closes the gap.",
    aca: "Imitation theory shows plain behaviour cloning lets each small slip push the next state off the expert’s path, so errors grow with the square of the task length unless corrective labels on the learner’s own states (DAgger) are added.",
    lab: "Robot-learning labs pair multi-peaked policies and action chunks with human-gated interventions, off-centre camera views and goal relabelling, to fill in recovery states without crashing hardware.",
    ind: "Warehouse and self-driving fleets find that more flawless teleoperated runs barely cut rare drift failures, so they invest in logging human takeovers and corrective shadow testing.",
    shortcut:
      "Recording more flawless expert runs. They only add examples where the learner already succeeds.",
    gap: "Clean demonstrations thicken coverage only where the policy already works. Covering off-track recovery states on purpose is still costly and dangerous to gather at scale in the physical world.",
    dis: "If adding more flawless expert runs cuts long-horizon drift failures as fast as adding recovery interventions at the learner’s own drifted states, then the shift in which states are covered is not the main bottleneck.",
    num: "T² not T",
    says: "errors grow with the square of the task length, not in step with it, once the learner leaves the expert’s path.",
    src: "Stanford AA203 optimal-control course, lecture 15.",
    nt: "Public evidence",
  },
  {
    g: "a",
    short: "Predict a summary, not every pixel",
    title: "Latent joint-embedding predictors (JEPA) against pixel world models",
    limit: "incentive or proxy gap",
    q: "Why does trying to predict every tiny pixel of a video often make a robot worse at planning its next move?",
    plain:
      "A camera frame is full of shadows, glare and background motion that the robot’s move cannot change. Predicting every dot wastes effort on that noise. Predicting a short summary of the scene keeps the focus on the object being touched, with extra balance rules so the model cannot cheat by giving every scene the same blank summary.",
    aca: "Theory shows pixel error weights busy background far above small contact changes, which motivates joint-embedding predictors with anti-collapse rules such as EMA teachers, VICReg and SIGReg.",
    lab: "Labs split between pixel video simulators and latent predictors such as V-JEPA 2, DINO-WM and LeWorldModel; planning in a feature space avoids spending capacity on leaves, shadows and flicker.",
    ind: "Embodied-AI and robotics teams prefer compact latent predictors for fast planning on edge hardware, but still need pixel or 3D renderers when people must inspect an imagined rollout or check a contact by eye.",
    shortcut:
      "Decoding every predicted future frame back into raw pixels, and treating pixel accuracy as the goal.",
    gap: "Latent prediction removes the pixel stand-in, but brings its own risk: the features can collapse, or a planner can exploit a feature space that hides a fatal contact behind a smooth vector.",
    dis: "If random busy background textures cut a latent planner’s success as sharply as a pixel planner of the same size, then the latent objective is not filtering out the irrelevant pixel noise.",
    num: "up to ~90×",
    says: "how much more pixel-error training can weight background clutter than small contact changes in manipulation tasks.",
    src: "University of Pennsylvania CIS 6280 world-models course.",
    nt: "Public evidence",
  },
  {
    g: "a",
    short: "Practise on your own video",
    title: "Autoregressive video world models: Self Forcing and fast sampling",
    limit: "feedback or delay",
    q: "Why do video simulators that look sharp for one second often melt into chaos when you steer them live?",
    plain:
      "Most video models practise guessing the next frame from a spotless real past frame. Steered live, each frame has to build on the model’s own slightly flawed last frame, and small mistakes stack up. Practising on its own rollouts teaches it to catch drift early; cutting fifty slow polish steps to a few removes the wait between actions.",
    aca: "Analysis isolates two bottlenecks: exposure bias (trained on clean pasts, never on its own errors) and slow multi-step sampling. Answers include Diffusion Forcing, Self Forcing, Causal Forcing, MeanFlow and distillation.",
    lab: "Interactive video world models such as Genie, Wayve GAIA-4 and Self-Forcing++ generate in causal chunks with cached memory, few-step flow maps and practice on their own rollouts, so the world answers user or robot actions live.",
    ind: "Simulation and gaming studios want frames in under 100 ms that stay coherent for minutes; production rollouts still degrade in fine physics, memory and rare cases once they run past the training horizon.",
    shortcut:
      "Training only on clean real past frames and running about fifty polish steps for every frame.",
    gap: "Self Forcing and few-step distillation narrow the train-test gap and cut sampling delay about tenfold, but the teacher’s short-horizon physics still caps how accurate the student can be.",
    dis: "If a model trained with Self Forcing and few-step distillation still falls apart at the same rollout step as a same-size model trained only on clean pasts, then exposure bias was not the main cause of the collapse.",
    num: "~10×",
    says: "lower sampling delay from Self Forcing with few-step flow distillation, against about fifty polish steps per frame before.",
    src: "University of Pennsylvania CIS 6280 world-models course, lectures 13–14.",
    nt: "Public evidence",
  },
  {
    g: "a",
    short: "Learn physics from video, act without waiting",
    title: "3D and 4D worlds, and real-time world-action models",
    limit: "waiting or movement",
    q: "How can a robot learn physics from watching video without becoming too slow to catch a slipping object?",
    plain:
      "Robot action logs are scarce; video of how things move is plentiful. A robot can practise predicting how a scene changes while it learns to move, which builds a feel for weight and push. But stopping to imagine a full future movie before every hand move makes it react too late, so the shared practice stays in training and the hand reacts directly at work.",
    aca: "Spatial modelling separates explicit 3D and 4D state (pointmaps, 3D splats, point tracks as in PointWorld) from 2D rendering; robotics separates action-only VLA policies from world-action models that train future prediction and motor actions together.",
    lab: "Labs converge on world-action models (DreamZero, UWM, DreamDojo, Fast-WAM, LingBot-VA) and native 3D generators (World Labs Marble, PointWorld), so robots learn physics from video while acting at 7 Hz or faster.",
    ind: "Warehouse and manipulation teams hit a wall when video imagination adds hundreds of milliseconds of control lag, which pushes them toward joint training with direct or overlapped action output.",
    shortcut:
      "Training only on scarce teleoperated action logs, or waiting for a slow video simulator to imagine every frame before each move.",
    gap: "Joint training carries rich physics over from unlabelled video, but imagining full high-resolution frames inside the live control loop breaks the time budget unless the imagining is skipped, overlapped or shrunk to light 3D point flows.",
    dis: "If a world-action model that skips imagining at run time falls to the same success as an action-only policy on new objects, or if imagine-then-act at 810 ms beats direct control at 190 ms on fast catches, then dropping the imagining is not keeping the physical gain.",
    num: "190 vs 810 ms",
    says: "Fast-WAM acting directly, against imagining the future first and then acting.",
    src: "University of Pennsylvania CIS 6280 world-models course, lecture 18.",
    nt: "Public evidence",
  },
  {
    g: "b",
    short: "Stage rare road hazards",
    title: "Driving simulators and rare-case testing",
    limit: "sample support",
    q: "How can a self-driving car practise rare road emergencies that almost never happen in normal fleet driving?",
    plain:
      "Road logs hold millions of routine trips but very few wrong-way cars or sudden storms. Plain replay breaks the moment the car steers differently, because the recorded street cannot react. A learned driving simulator generates fresh camera and depth-sensor views that react to every turn or brake, so rare events can be staged and practised safely.",
    aca: "Surveys sort driving world models into generating the future world (image, bird’s-eye, occupancy, point cloud), planning behaviour, and both together; replaying logs fails once a new planner leaves the recorded path.",
    lab: "The Waymo World Model (February 2026) adapts Google DeepMind’s Genie 3 to produce matched camera and 3D LiDAR output, steered by driving actions, scene layout and language; alongside Wayve GAIA-4, Waabi UniSim and NVIDIA Cosmos-Drive.",
    ind: "Robotaxi and trucking fleets log hundreds of millions of real miles yet still meet too few crashes, wrong-way drivers and extreme weather, so controllable what-if simulation is a core part of safety checks before a new city.",
    shortcut:
      "Replaying fixed road logs, which cannot react when the car steers differently, or training the simulator only on fleet data.",
    gap: "Video pretraining widens rare-case coverage a great deal, but certifying that a generated rare event obeys exact sensor physics, occlusion and how other road users react is still unsolved.",
    dis: "If a planner checked on generated rare events fails as often on real staged hazards on a closed track as a planner checked only on log replay, or if generated LiDAR returns contradict what should be hidden, then the simulator is not closing the rare-case gap.",
    num: "100s of millions",
    says: "of real miles logged by robotaxi and trucking fleets, which still hold too few rare hazards to test on.",
    src: "the driving-simulator trend, drawing on the Waymo World Model post and a driving world-model survey.",
    nt: "Company report",
  },
  {
    g: "b",
    short: "Forecast weather and cells in minutes",
    title: "Scientific world models: weather, climate and cells",
    limit: "boundary constraint",
    q: "How can a learned weather or cell simulator run in minutes without blurring away rare extreme storms?",
    plain:
      "Classical weather code solves tiny physical steps one by one, so many test futures take hours. A learned simulator takes twelve-hour strides learned from decades of records. Instead of one average future, where rival storm paths blur together, it draws dozens of sharp branch futures so planners can see the real risk.",
    aca: "Scientific machine learning builds learned emulators on spherical meshes and multi-scale graphs; a single average rollout blurs fine turbulence over long horizons unless ensemble sampling or conservation rules are built in.",
    lab: "Google DeepMind’s GraphCast and diffusion-based GenCast make 15-day global ensemble forecasts (0.25° grid, over 80 variables) in 8 minutes; GenBio AI’s AIDO Cell Simulator carries the idea to how cells respond to perturbations.",
    ind: "Weather agencies, grid operators, insurers and biotech teams use them for much faster ensemble risk sweeps, but keep physics solvers and wet-lab assays as ground truth whenever conditions drift outside the past record.",
    shortcut:
      "Stepping stiff equations forward on a supercomputer for hours, or putting out one blurred average future.",
    gap: "Trained on past records rather than the conservation laws themselves, these simulators can break mass or energy balance, or under-predict climate or biological changes never seen before.",
    dis: "If a learned weather or cell model drifts into breaking energy or mass balance over multi-week rollouts, or scores worse than a physics solver in climates outside the record, then learned transitions cannot replace explicit conservation rules alone.",
    num: "97.4%",
    says: "of 1,320 evaluated targets where GenCast beat ECMWF’s physics-based ensemble forecast, with 15-day forecasts made in 8 minutes.",
    src: "Google DeepMind’s GenCast paper.",
    nt: "Company report",
  },
  {
    g: "b",
    short: "Write beliefs as runnable code",
    title: "Code and executable world models for agents",
    limit: "incentive or proxy gap",
    q: "Why do language agents often talk themselves into wrong plans, and how does turning their beliefs into code help?",
    plain:
      "When an agent predicts what happens next as a text story, a smooth sentence can hide a broken rule, and grading its own story rarely catches it. Writing its picture of the world as runnable code lets every step of a plan be tested before acting. When real feedback disagrees with the code, the mismatch points at the exact rule to fix.",
    aca: "Agent research splits a language model into four world-model roles and shows that self-grading in prose has blind spots unless it is grounded in code or in outside counterexamples (WorldCoder, RAP, CWM).",
    lab: "Labs train execution-trace models such as CWM 32B and models that write Python transition simulators, revise them on counterexamples, and search inside sandboxes before touching real software or robots.",
    ind: "Coding, browser and workflow agents do well in reversible, test-checked sandboxes (repositories, containers, unit tests) but break down in open-ended business workflows with undocumented state, where self-judging agents claim tasks are done.",
    shortcut:
      "Letting the agent predict outcomes in free text and then grade its own plan.",
    gap: "Simulating state changes in prose makes every rollout an unchecked guess. Code exposes exact counterexamples, but only where the rules can be written down cleanly.",
    dis: "If an agent that writes and revises world-model code misses state-change bugs more often than a prose-only planner on multi-step puzzles or software tasks, then running code is not closing the self-grading gap.",
    num: "4 roles",
    says: "a language model plays in a world model: reading the state, choosing actions, predicting the next state, and judging the result.",
    src: "University of Pennsylvania CIS 6280 world-models course, lecture 19.",
    nt: "Public evidence",
  },
  {
    g: "c",
    short: "Grade physics, not polish",
    title: "Physics tests, control probes and what-if evaluation",
    limit: "incentive or proxy gap",
    q: "Why can a video simulator win every beauty contest yet still fail simple physics tests?",
    plain:
      "Most video tests grade how pretty and smooth a clip looks, not whether objects obey physics. A model can top that score while a rolling ball shrinks or a hidden chair vanishes. The new tests send the same command to every model, time how fast the scene reacts, check that shapes keep their size, and test memory when you revisit a room.",
    aca: "New 2025–26 suites split looks from physics: WorldModelBench (67K human labels, 14 models) flags mass-conservation breaks that video-quality scores miss; WorldScore has 3,000 test cases; Physics-IQ Verified fixes 57.6% of samples and reshuffles the ranking; WorldMark (500 cases, 10 models) probes response delay, direction and memory as a control system.",
    lab: "Labs still market video world models with chosen demos and looks leaderboards, while their own safety and robotics teams lean on closed-loop task success and controlled physics recordings to pick a model.",
    ind: "Driving and robotics teams cannot sign off a simulator on looks: one teleporting object, or a late response to a changed command, breaks closed-loop testing.",
    shortcut:
      "Ranking world models by visual sharpness, or by one collapsed path error.",
    gap: "Looks scores are a weak stand-in that is easy to game, while standard, action-matched, human-checked physics tests are slow and costly to build for every new kind of model.",
    dis: "If the models that top looks leaderboards also top controlled physics tests, command purity and closed-loop robot success, without special physics benchmarks, then the gap between looks and physics is overstated.",
    num: "57.6%",
    says: "of Physics-IQ samples fixed in the Verified version; the new model ranking agrees with the old one at only 0.46 on a rank-correlation scale.",
    src: "Physics-IQ Verified benchmark.",
    nt: "Public evidence",
  },
  {
    g: "c",
    short: "Score how believable a future is",
    title: "Exact-likelihood normalizing flows as world models",
    limit: "information",
    q: "Why does being able to score how believable a predicted future is, not just draw one, matter for safe planning?",
    plain:
      "Most video models can draw a crisp next frame but cannot say how likely a given future really is, so a planner can chase neat dream states that could never happen. A reversible flow model links every scene to simple noise through a two-way map, so it can both draw distinct futures and give an exact score for whether a planned state is real.",
    aca: "Transformer normalizing flows (TARFlow, STARFlow, STARFlow-V, STARFlow2) bring back exact likelihood; Normalizing Flow World Models lift Push-T success from 34% to 86% and read out a 6-step collision exactly (0.97 against 0.05–0.07).",
    lab: "Most labs default to latent diffusion or flow matching; specialist groups test scalable flows (STARFlow FID 2.40) because a reversible map gives exact density, free out-of-distribution scoring and exact branch likelihoods.",
    ind: "Robotics and safety-planning teams need calibrated uncertainty, but flows face extra compute in their reversible blocks and less mature tooling than diffusion transformers.",
    shortcut:
      "Approximating likelihood with a bound (VAEs), or giving up exact scores altogether (diffusion, GANs).",
    gap: "Diffusion and flow-matching models draw crisp samples but cannot cheaply score exact likelihoods for planning; reversible flows restore them at similar visual quality, but are still early in large 3D and robot use.",
    dis: "If an exact-likelihood flow world model cannot beat a same-size diffusion world model at spotting failed rollouts or scoring branching outcomes, then exact scores do not turn into a planning advantage.",
    num: "34% → 86%",
    says: "Push-T task success when a normalizing-flow world model shapes its space around how actions change the scene.",
    src: "Normalizing Flow World Models results, from the University of Pennsylvania CIS 6280 course notes.",
    nt: "Public evidence",
  },
  {
    g: "c",
    short: "Shared base models, curated video",
    title: "World foundation models: data, curation and compute walls",
    limit: "waiting or movement",
    q: "Why are physical-AI teams moving from small custom simulators to adapting large shared video world models?",
    plain:
      "A strong video simulator needs huge compute and hundreds of millions of filtered clips; raw web video is full of cuts and shaky zooms that teach bad physics. Few robot teams can pay that alone. So labs release one shared base world model plus smaller fast transfer tools, and each team adapts the base to its own robots.",
    aca: "Analyses show scraped web video lacks four things physical world models need: action conditioning, what-if coverage, informative contact and checked ground truth. Long-horizon attention also hits quadratic compute and memory-movement walls.",
    lab: "NVIDIA Cosmos: Cosmos-Predict2.5 (2B and 14B) trained on 200M curated clips with RL post-training and Cosmos-Reason1 grounding, plus Cosmos-Transfer2.5 at 3.5× smaller, released with open weights.",
    ind: "Robotics and driving start-ups cannot pretrain a 14B video model on 200M clips themselves, so the stack splits into vendor base models plus domain post-training and compressed transfer models that fit latency and GPU budgets.",
    shortcut:
      "Every team training its own brittle simulator from scratch on a small set of in-house logs.",
    gap: "Curated video and open base models lower the cost of realistic simulation, but raw video volume alone hits a ceiling without action-matched sensor logs, 3D geometry and memory-bounded inference.",
    dis: "If small simulators trained only on in-house robot or driving logs match the physical generalization and synthetic-data value of a 200M-clip base model at lower total compute, then general pretraining is not paying off.",
    num: "200M",
    says: "curated video clips behind NVIDIA’s Cosmos-Predict2.5 base models (2B and 14B parameters).",
    src: "NVIDIA’s Cosmos-Predict2.5 report.",
    nt: "Company report",
  },
];

export const FR_WORLD_MODELS_L: string[] = [
  "feedback or delay",
  "information",
  "sample support",
  "incentive or proxy gap",
  "waiting or movement",
  "boundary constraint",
];

const TAG_MAP: Record<string, StatusKind> = {
  "Public evidence": "public",
  "Company report": "company",
};

/** The twelve world-model trends in chain order with typed StatusKind tags. */
export const FR_WORLD_MODELS_TRENDS: ChainTrend[] = FR_WORLD_MODELS_T.map(
  (t) => ({
    ...t,
    nt: TAG_MAP[t.nt] ?? "public",
  }),
);

/** The three groups, left to right: six mechanisms two by two, then three systems and three tests. */
export const FR_WORLD_MODELS_GROUPS: ChainGroup[] = [
  {
    key: "a",
    name: FR_WORLD_MODELS_G.a,
    line: "How the predicting works, and how robots stay safe when reality drifts",
    cols: 2,
  },
  {
    key: "b",
    name: FR_WORLD_MODELS_G.b,
    line: "Where learned simulators already stand in for road tests, supercomputers and sandboxes",
    cols: 1,
  },
  {
    key: "c",
    name: FR_WORLD_MODELS_G.c,
    line: "Why sharp video still fails physics tests, and what data and compute walls bound it",
    cols: 1,
  },
];

export const FR_WORLD_MODELS_TEXT: ChainText = {
  kicker: "Frontier themes · world models",
  title: "How does a machine learn to predict what happens next,",
  titleEm: "and how do we know it got the physics right?",
  dek: "World models from start to finish: six mechanisms that do the predicting, three systems already running on them, and three ways to check them and pay for them. Twelve trends, each seen from academia, the labs and industry.",
  tags: [
    { kind: "public", text: "Public evidence · courses and papers" },
    { kind: "company", text: "Company report · labs" },
    { kind: "reading", text: "Our reading" },
  ],
  lead: "A world model is a learned simulator. It predicts how a scene, a road, the weather or a program will change after an action, so a robot, a car or an agent can try a move in its head before trying it for real. The mechanisms are a handful of tricks: replan a few steps at a time, turn noise into a sharp choice, predict a summary instead of every pixel, practise on your own mistakes, and learn physics from video without slowing down the hand.",
  para: "Those tricks now run real systems: driving simulators that stage rare hazards (the Waymo World Model built on Genie 3, Wayve GAIA-4, NVIDIA Cosmos-Drive), 15-day weather forecasts in minutes (Google DeepMind GenCast), and agents that write their beliefs as code. The hard part has moved to checking. A clip can look perfect while a ball quietly shrinks or a chair vanishes, so new tests (WorldMark, Physics-IQ Verified, WorldModelBench, WorldScore) grade the physics, not the polish.",
  figures: [
    {
      v: "97.4%",
      t: "of 1,320 forecast targets where GenCast beat the leading physics-based ensemble, in 8 minutes",
      up: true,
    },
    {
      v: "190 vs 810 ms",
      t: "a robot acting directly, against imagining the future as video first",
      up: true,
    },
    {
      v: "34% → 86%",
      t: "Push-T task success for a world model that can score how believable a future is (a normalizing flow)",
      up: true,
    },
    {
      v: "57.6%",
      t: "of a physics test’s samples had to be fixed, and the model ranking reshuffled",
    },
  ],
  chainHead: "From mechanism, to system, to evaluation",
  chainAria: "Twelve world-model trends in three groups",
  back: "↺ What the tests in C catch goes back to the mechanisms in A.",
  scaleNote:
    "Drawn to scale by trend: every trend gets the same tile, so a group’s width follows how many trends it holds (6, 3 and 3). Each tile names the basic limit the source gives that trend.",
  connectHead: "The same limits travel along the chain",
  connectText:
    "Read across a row: the limit a mechanism runs into shows up again in the systems built on it and in the tests that check them. Imitation drift and rare road hazards are both a shortage of the right examples. Pixel scores, prose self-grading and pretty-video leaderboards are all a stand-in score mistaken for the goal.",
  colHeads: ["A · Mechanisms", "B · Systems", "C · Evaluation and cost"],
  tableAria: "Six basic limits by group",
  connectNote:
    "No dated series is given here: the trends come from lectures and papers of different dates, so they show how the parts connect, not how fast each one moves.",
  care: [
    "The numbers come from different studies with different setups. Do not compare one trend’s number with another’s.",
    "The industry lines are the source’s summary of practice. Few of them carry a figure, so they are marked as a reading, not a measurement.",
    'The "what would show it wrong" tests are tests the source proposes. The source does not report running them.',
    "Benchmark and forecast results come from the teams that built the model or the test. For driving simulators, the source notes that no independent safety certification of a neural sensor simulator has been published.",
    "Learned weather and cell simulators are trained on past records, so a strong score inside that record says little about a climate or a cell state never seen before.",
  ],
  source:
    "Sources: a world-model research atlas that reads Stanford’s optimal-control course (AA203) and generative-models course (CME296), the University of Pennsylvania world-models course (CIS 6280), and public papers and posts from Google DeepMind (GenCast), Waymo (Waymo World Model), NVIDIA (Cosmos), and the WorldMark, Physics-IQ Verified, WorldModelBench and WorldScore benchmarks.",
};
