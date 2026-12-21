import { FileSystemAdapter, ItemView, Notice, Plugin, WorkspaceLeaf } from "obsidian";
import { lstat, open, realpath } from "node:fs/promises";
import { isAbsolute, join, relative, resolve, sep } from "node:path";

const VIEW = "trace-code-graph";
const DATA = ".trace-graphs";
const PROJECT = /^[a-zA-Z0-9-]{1,45}-[a-f0-9]{16}$/;
const ID = /^(repository|[a-f0-9]{32})$/;
const GENERATION = /^[a-f0-9]{16}$/;
const SHARD = /^[a-f0-9]$/;
const PAGE = 24;
const MAX_VISIBLE_TREE = 240;
const MAX_CANVAS_EDGES = 3_000;
const MAX_READ = 8 * 1024 * 1024;
const MAX_SOURCE = 256_000;
const WIDTH = 216;
const HEIGHT = 56;
const DX = 270;
const DY = 74;
const SVG = "http://www.w3.org/2000/svg";
const GROUPS = new Set(["repository", "directory", "package", "module", "namespace", "class", "interface"]);
const PRIVATE_DIRS = new Set([
    ".git", ".hg", ".agent-memory", ".obsidian", ".trace-graphs", ".venv", ".pytest_cache",
    ".hypothesis", "__pycache__", "node_modules", ".astro", ".next", "dist",
]);
const PRIVATE_FILES = /^(\.npmrc|\.pypirc|credentials\.json|id_rsa|id_ed25519)$|\.(key|pem|pfx|p12|sqlite|sqlite3|db)$/i;

type Entity = {
    id: string; parent: string | null; kind: string; name: string; path: string;
    line: number | null; openable: boolean; children: number;
};
type Branch = { node: Entity; children: Entity[] };
type Link = [peer: string, kind: string, confidence: string, path: string, line: number | null, column: number | null,
    openable: boolean, peerName: string];
type Links = { incoming: Link[]; outgoing: Link[] };
type Catalog = [qualified: string, entity: Entity][];
type Evidence = {
    type: string; reference: string | null; freshness: string; availability: string;
    path?: string; commit?: string; message_id?: number;
};
type HistoryEvent = {
    id: number; type: string; relationship: string; status: string; freshness: string;
    supersededBy: number | null; evidence: Evidence[];
};
type History = { attached: Record<string, number[]>; records: Record<number, HistoryEvent> };
type Manifest = {
    version: number; name: string; root: string; generation: string; nodeCount: number;
    edgeCount: number; links: string[]; indexGeneration: string; history?: boolean;
    explorerVersion?: number; explorerMeta?: string;
};

type LayerKey = "structural" | "episodic" | "transcript" | "git" | "historical";
type NodeTypeKey =
    | "repository" | "directory" | "file" | "symbol"
    | "decision" | "finding" | "transcript" | "git_commit"
    | "verified_evidence" | "superseded" | "unresolved";
type RelGroupKey = "dependencies" | "calls" | "decisions" | "evidence" | "supersession" | "relocation" | "conflicts";
type StatusFilterKey = "current" | "changed" | "superseded" | "unresolved" | "ambiguous";
type PresetKey = "architecture" | "memory" | "evolution" | "complete";
type SettingsTab = "display" | "colours" | "forces";

type ChangedFileEntry = { path: string; status: string; oldPath?: string; similarity?: number };

type ExplorerNode = {
    id: string;
    layer: LayerKey;
    kind: string;
    eventType?: string;
    originalId: string;
    shortSha?: string;
    label: string;
    author?: string | null;
    parents?: string[];
    changedFiles?: ChangedFileEntry[];
    changedFileCount?: number;
    renameCount?: number;
    commitOrder?: number;
    path?: string | null;
    originalPath?: string | null;
    resolvedPath?: string | null;
    originalSymbol?: string | null;
    line?: number | null;
    endLine?: number | null;
    language?: string | null;
    parentId?: string | null;
    dirGroup?: string;
    degree?: number;
    timestamp?: string | null;
    eventTime?: string | null;
    recordedTime?: string | null;
    commitTime?: string | null;
    sessionId?: string | null;
    role?: string | null;
    source?: string | null;
    provenance: string;
    freshness: string;
    identityStatus: string;
    lifecycle: string;
    verification: string;
    relocationEvidence?: string | null;
    candidatePaths?: string[];
    supersededBy?: number | null;
    conflictsWith?: number[];
    notes?: string[];
    availability: string;
    openable: boolean;
    projectId: string;
    command?: string;
    contentExported?: boolean;
    isInferred?: boolean;
    counts?: { symbols: number; events: number; transcripts: number; commits: number; historicalRefs: number };
    flags?: string[];
    messageCount?: number;
};

type ExplorerEdge = {
    id: string;
    source: string;
    target: string;
    kind: string;
    layer: LayerKey;
    evidenceRef: string;
    resolutionStatus: string;
    timestamp?: string | null;
    weight?: number;
    confidence?: string;
    label?: string;
    dir?: "in" | "out";
    isInferred?: boolean;
    changeType?: string;
    evidenceReference?: string | null;
    command?: string | null;
};

type ExplorerMeta = {
    schemaVersion: number;
    projectName: string;
    projectKey: string;
    includeHistory: boolean;
    nodeCount: number;
    edgeCount: number;
    globalNodeCount: number;
    globalEdgeCount: number;
    fileCount?: number;
    directoryCount?: number;
    totalReachableCommits?: number;
    exportedGitCommits?: number;
    layerCounts: Record<string, number>;
    kindCounts: Record<string, number>;
    lifecycleCounts: Record<string, number>;
    nodeShards: string[];
    edgeShards: string[];
    unassignedEventCount: number;
    unassignedSessionCount: number;
    timeRange: { earliest: string | null; latest: string | null };
    sessions: string[];
    truncated: Record<string, boolean>;
    privacyWarning?: string | null;
};

type GitHistoryIndex = {
    totalReachableCommits: number;
    exportedCommits: number;
    pageSize: number;
    truncated: boolean;
    commits: {
        id: string; sha: string; shortSha: string; label: string;
        author?: string | null; commitTime?: string | null; parents: string[];
        changedFileCount: number; renameCount: number;
    }[];
};

type ExplorerSearchItem = {
    id: string; layer: LayerKey; kind: string; label: string; path?: string | null;
    line?: number | null; freshness?: string; lifecycle?: string; identityStatus?: string; shard: string;
};

type TimelineEntry = {
    nodeId: string; layer: LayerKey; kind: string; label: string;
    eventTime: string | null; recordedTime: string | null; commitTime: string | null;
    sortTime: string | null; sessionId: string | null;
};

type UnassignedData = { events: string[]; sessions: string[] };

const DARK_TYPE_COLORS: Record<NodeTypeKey, string> = {
    repository: "#F1F5F9",
    directory: "#94A3B8",
    file: "#60A5FA",
    symbol: "#67E8F9",
    decision: "#FBBF24",
    finding: "#FB923C",
    transcript: "#A78BFA",
    git_commit: "#F472B6",
    verified_evidence: "#34D399",
    superseded: "#F87171",
    unresolved: "#64748B",
};

const LIGHT_TYPE_COLORS: Record<NodeTypeKey, string> = {
    repository: "#0F172A",
    directory: "#475569",
    file: "#2563EB",
    symbol: "#0891B2",
    decision: "#B45309",
    finding: "#C2410C",
    transcript: "#6D28D9",
    git_commit: "#BE185D",
    verified_evidence: "#059669",
    superseded: "#DC2626",
    unresolved: "#475569",
};

const NODE_TYPE_KEYS: NodeTypeKey[] = [
    "repository", "directory", "file", "symbol",
    "decision", "finding", "transcript", "git_commit",
    "verified_evidence", "superseded", "unresolved",
];

type ExplorerSettings = {
    display: {
        nodeSize: number;
        nodeSpacing: number;
        edgeThickness: number;
        edgeOpacity: number;
        labelSize: number;
        labelThreshold: number;
        background: string;
        sizeByConnectivity: boolean;
        highlightNeighbors: boolean;
        layerColors: Record<LayerKey, string>;
        typeColors: Record<NodeTypeKey, string>;
    };
    forces: {
        centerForce: number;
        repulsion: number;
        linkStrength: number;
        linkDistance: number;
        collisionAvoidance: boolean;
        collisionRadius: number;
        clusterSeparation: number;
    };
    performance: {
        maxVisibleNodes: number;
        adaptiveRendering: boolean;
        reducedMotion: boolean;
        progressiveLoading: boolean;
    };
};

function defaultSettings(): ExplorerSettings {
    return {
        display: {
            nodeSize: 1.0,
            nodeSpacing: 14,
            edgeThickness: 0.9,
            edgeOpacity: 0.34,
            labelSize: 11,
            labelThreshold: 0.5,
            background: "theme",
            sizeByConnectivity: true,
            highlightNeighbors: true,
            layerColors: {
                structural: DARK_TYPE_COLORS.file,
                episodic: DARK_TYPE_COLORS.decision,
                transcript: DARK_TYPE_COLORS.transcript,
                git: DARK_TYPE_COLORS.git_commit,
                historical: DARK_TYPE_COLORS.unresolved,
            },
            typeColors: { ...DARK_TYPE_COLORS },
        },
        forces: {
            centerForce: 0.02,
            repulsion: 5200,
            linkStrength: 0.05,
            linkDistance: 108,
            collisionAvoidance: true,
            collisionRadius: 14,
            clusterSeparation: 0.72,
        },
        performance: {
            maxVisibleNodes: 280,
            adaptiveRendering: true,
            reducedMotion: false,
            progressiveLoading: true,
        },
    };
}

function mergeSettings(raw: unknown): ExplorerSettings {
    const base = defaultSettings();
    if (!raw || typeof raw !== "object") return base;
    const obj = raw as Record<string, Record<string, unknown>>;
    const num = (v: unknown, fallback: number, min: number, max: number) =>
        typeof v === "number" && Number.isFinite(v) ? Math.max(min, Math.min(max, v)) : fallback;
    const bool = (v: unknown, fallback: boolean) => (typeof v === "boolean" ? v : fallback);
    const hex = (v: unknown, fallback: string) =>
        typeof v === "string" && (v === "theme" || /^#[0-9a-fA-F]{6}$/.test(v)) ? v : fallback;

    if (obj.display) {
        const d = obj.display;
        base.display.nodeSize = num(d.nodeSize, base.display.nodeSize, 0.5, 2.0);
        base.display.nodeSpacing = num(d.nodeSpacing, base.display.nodeSpacing, 2, 48);
        base.display.edgeThickness = num(d.edgeThickness, base.display.edgeThickness, 0.4, 2.5);
        base.display.edgeOpacity = num(d.edgeOpacity, base.display.edgeOpacity, 0.1, 1.0);
        base.display.labelSize = num(d.labelSize, base.display.labelSize, 9, 16);
        base.display.labelThreshold = num(d.labelThreshold, base.display.labelThreshold, 0.25, 1.5);
        base.display.background = hex(d.background, base.display.background);
        base.display.sizeByConnectivity = bool(d.sizeByConnectivity, base.display.sizeByConnectivity);
        base.display.highlightNeighbors = bool(d.highlightNeighbors, base.display.highlightNeighbors);
        if (d.layerColors && typeof d.layerColors === "object") {
            const lc = d.layerColors as Record<string, unknown>;
            for (const key of ["structural", "episodic", "transcript", "git", "historical"] as LayerKey[]) {
                base.display.layerColors[key] = hex(lc[key], base.display.layerColors[key]);
            }
        }
        if (d.typeColors && typeof d.typeColors === "object") {
            const tc = d.typeColors as Record<string, unknown>;
            for (const key of NODE_TYPE_KEYS) {
                base.display.typeColors[key] = hex(tc[key], base.display.typeColors[key]);
            }
        }
    }
    if (obj.forces) {
        const f = obj.forces;
        base.forces.centerForce = num(f.centerForce, base.forces.centerForce, 0.005, 0.08);
        base.forces.repulsion = num(f.repulsion, base.forces.repulsion, 800, 12000);
        base.forces.linkStrength = num(f.linkStrength, base.forces.linkStrength, 0.01, 0.15);
        base.forces.linkDistance = num(f.linkDistance, base.forces.linkDistance, 40, 220);
        base.forces.collisionAvoidance = bool(f.collisionAvoidance, base.forces.collisionAvoidance);
        base.forces.collisionRadius = num(f.collisionRadius, base.forces.collisionRadius, 2, 48);
        base.forces.clusterSeparation = num(f.clusterSeparation, base.forces.clusterSeparation, 0, 1.5);
    }
    if (obj.performance) {
        const p = obj.performance;
        base.performance.maxVisibleNodes = Math.round(num(p.maxVisibleNodes, base.performance.maxVisibleNodes, 60, 1000));
        base.performance.adaptiveRendering = bool(p.adaptiveRendering, base.performance.adaptiveRendering);
        base.performance.reducedMotion = bool(p.reducedMotion, base.performance.reducedMotion);
        base.performance.progressiveLoading = bool(p.progressiveLoading, base.performance.progressiveLoading);
    }
    return base;
}

type ViewMode = "explorer" | "tree";
type ViewState = {
    project: string;
    mode: ViewMode;
    preset: PresetKey;
    root: string;
    selected: string;
    expanded: string[];
    zoom: number;
    cross: boolean;
    level: number;
    depth: number;
    leftOpen: boolean;
    rightOpen: boolean;
    inspectorPinned: boolean;
    fullCanvas: boolean;
    scope: "global" | "local";
    focusId: string | null;
};

type Positioned = { node: Entity; parent?: string; depth: number; x: number; y: number };
type SimNode = {
    data: ExplorerNode;
    x: number; y: number; vx: number; vy: number;
    radius: number; degree: number; clusterKey: string; pinned: boolean;
};

function initial(project = ""): ViewState {
    return {
        project,
        mode: "explorer",
        preset: "architecture",
        root: "repository",
        selected: "repository",
        expanded: [],
        zoom: 1,
        cross: true,
        level: 1,
        depth: 2,
        leftOpen: true,
        rightOpen: false, // Auto-collapsed until a node is selected or pinned!
        inspectorPinned: false,
        fullCanvas: false,
        scope: "global",
        focusId: null,
    };
}

function relGroupOf(kind: string): RelGroupKey {
    if (kind === "IMPORTS" || kind === "DEPENDS_ON" || kind === "INHERITS" || kind === "IMPLEMENTS" || kind === "CONTAINS") return "dependencies";
    if (kind === "CALLS" || kind === "REFERENCES") return "calls";
    if (kind === "AFFECTS" || kind === "RECORDED_FOR" || kind === "TESTS" || kind === "OBSERVED_IN") return "decisions";
    if (kind === "SUPPORTED_BY" || kind === "BELONGS_TO_SESSION" || kind === "MODIFIED_BY" || kind === "PARENT_OF") return "evidence";
    if (kind === "SUPERSEDES") return "supersession";
    if (kind === "RELOCATED_TO") return "relocation";
    if (kind === "CONFLICTS_WITH") return "conflicts";
    return "dependencies";
}

function hashSeed(input: string): number {
    let h = 2166136261;
    for (let i = 0; i < input.length; i++) {
        h ^= input.charCodeAt(i);
        h = Math.imul(h, 16777619);
    }
    return (h >>> 0) / 4294967295;
}

// O(N) uniform spatial hash grid for fast collision avoidance & short-range repulsion.
class SpatialGrid {
    private cells = new Map<string, number[]>();
    constructor(private cellSize: number) {}

    private key(cx: number, cy: number): string { return `${cx},${cy}`; }

    insert(index: number, x: number, y: number) {
        const k = this.key(Math.floor(x / this.cellSize), Math.floor(y / this.cellSize));
        let bucket = this.cells.get(k);
        if (!bucket) { bucket = []; this.cells.set(k, bucket); }
        bucket.push(index);
    }

    queryNeighbors(x: number, y: number, radius: number, visit: (idx: number) => void) {
        const minCx = Math.floor((x - radius) / this.cellSize);
        const maxCx = Math.floor((x + radius) / this.cellSize);
        const minCy = Math.floor((y - radius) / this.cellSize);
        const maxCy = Math.floor((y + radius) / this.cellSize);
        for (let cx = minCx; cx <= maxCx; cx++) {
            for (let cy = minCy; cy <= maxCy; cy++) {
                const bucket = this.cells.get(this.key(cx, cy));
                if (!bucket) continue;
                for (let k = 0; k < bucket.length; k++) visit(bucket[k]);
            }
        }
    }
}

function clusterOf(node: ExplorerNode): string {
    if (node.layer === "structural") {
        if (node.dirGroup) return node.dirGroup;
        if (node.path && node.path !== ".") {
            const clean = node.path.replace(/\\/g, "/");
            if (node.kind === "directory" || node.kind === "package") return clean;
            const idx = clean.lastIndexOf("/");
            return idx > 0 ? clean.slice(0, idx) : ".";
        }
        return ".";
    }
    if (node.layer === "episodic") {
        if (node.originalPath || node.path) {
            const p = (node.resolvedPath ?? node.originalPath ?? node.path ?? "").replace(/\\/g, "/");
            const idx = p.lastIndexOf("/");
            return `mem:${idx > 0 ? p.slice(0, idx) : p}`;
        }
        return `mem:${node.eventType ?? node.kind}`;
    }
    if (node.layer === "transcript") {
        return `session:${node.sessionId ?? "unknown"}`;
    }
    if (node.layer === "git") {
        const ts = node.commitTime ?? node.timestamp ?? "";
        return ts.length >= 7 ? `git:${ts.slice(0, 7)}` : "git:undated";
    }
    return "hist:references";
}

function clusterLabel(key: string): string {
    if (key === ".") return "Root";
    if (key.startsWith("mem:")) return `Investigation · ${key.slice(4)}`;
    if (key.startsWith("session:")) return `Session · ${key.slice(8, 28)}`;
    if (key.startsWith("git:")) return `Git · ${key.slice(4)}`;
    if (key === "hist:references") return "Historical refs";
    return key;
}

function isAnchorKind(kind: string): boolean {
    return kind === "repository" || kind === "directory" || kind === "package";
}

function nodeTypeKey(n: ExplorerNode): NodeTypeKey {
    if (n.layer === "structural") {
        if (n.kind === "repository") return "repository";
        if (n.kind === "directory" || n.kind === "package") return "directory";
        if (n.kind === "file" || n.kind === "module") return "file";
        return "symbol";
    }
    if (n.layer === "episodic") {
        if (n.kind === "decision" || n.eventType === "decision") return "decision";
        return "finding";
    }
    if (n.layer === "transcript") return "transcript";
    if (n.layer === "git") return "git_commit";
    return "unresolved";
}

function nodeCategoryKey(n: ExplorerNode): string {
    return nodeTypeKey(n);
}

async function readJson<T>(adapter: FileSystemAdapter, path: string, marked = false): Promise<T> {
    const root = await realpath(adapter.getBasePath());
    const local = resolve(root, path);
    const relLocal = relative(root, local);
    if (!relLocal || relLocal === ".." || relLocal.startsWith(`..${sep}`) || isAbsolute(relLocal)) {
        throw new Error("Snapshot path escapes the vault.");
    }
    if (relative(local, await realpath(local)) !== "") throw new Error("Redirected graph files cannot be opened.");
    const stat = await adapter.stat(path);
    if (stat?.type !== "file" || stat.size > MAX_READ) throw new Error("A graph file is missing or exceeds its size limit.");
    const text = await adapter.read(path);
    if (text.length > MAX_READ) throw new Error("A graph file exceeds its size limit.");
    const body = marked ? text.slice(text.indexOf("\n") + 1) : text;
    try {
        return JSON.parse(body) as T;
    } catch {
        throw new Error("Malformed graph snapshot JSON. Export it again with TRACE.");
    }
}

class Snapshot {
    private cache = new Map<string, Promise<unknown>>();
    private catalogRead?: Promise<Catalog>;
    private historyRead?: Promise<History>;
    private explorerMetaRead?: Promise<ExplorerMeta>;
    private explorerGlobalRead?: Promise<{ nodes: ExplorerNode[]; edges: ExplorerEdge[] }>;
    private explorerGitRead?: Promise<GitHistoryIndex>;
    private explorerSearchRead?: Promise<ExplorerSearchItem[]>;
    private explorerTimelineRead?: Promise<TimelineEntry[]>;
    private explorerUnassignedRead?: Promise<UnassignedData>;
    private shardById = new Map<string, string>();
    private nodeCache = new Map<string, ExplorerNode>();

    private constructor(private adapter: FileSystemAdapter, private base: string, readonly meta: Manifest) {}

    static async open(adapter: FileSystemAdapter, project: string): Promise<Snapshot> {
        if (!PROJECT.test(project)) throw new Error("Select a TRACE project.");
        const base = `${DATA}/${project}`;
        const meta = await readJson<Manifest>(adapter, `${base}/current.json`, true);
        if (meta.version !== 1 || !GENERATION.test(meta.generation) || meta.root !== "repository"
            || !Number.isInteger(meta.nodeCount) || meta.nodeCount < 1 || meta.nodeCount > 50_000
            || !Array.isArray(meta.links)) {
            throw new Error("This graph format is unsupported. Export it again with TRACE.");
        }
        return new Snapshot(adapter, `${base}/${meta.generation}`, meta);
    }

    get hasExplorer(): boolean {
        return this.meta.explorerVersion === 2 && this.meta.explorerMeta === "explorer-meta.json";
    }

    private shard<T>(file: string): Promise<T> {
        const existing = this.cache.get(file);
        if (existing) {
            this.cache.delete(file);
            this.cache.set(file, existing);
            return existing as Promise<T>;
        }
        const request = readJson<T>(this.adapter, `${this.base}/${file}`).catch((error) => {
            this.cache.delete(file);
            throw error;
        });
        this.cache.set(file, request);
        if (this.cache.size > 16) this.cache.delete(this.cache.keys().next().value!);
        return request;
    }

    // ---- v1 methods (preserved for Tree View) ----
    async branch(id: string): Promise<Branch | undefined> {
        if (!ID.test(id)) return undefined;
        const data = await this.shard<Record<string, Branch>>(`nodes-${id[0]}.json`);
        return data[id];
    }

    async links(id: string): Promise<Links> {
        if (ID.test(id) && this.meta.links.includes(id[0])) {
            const data = await this.shard<Record<string, Links>>(`links-${id[0]}.json`);
            if (data[id]) return data[id];
        }
        return { incoming: [], outgoing: [] };
    }

    async search(query: string): Promise<Entity[]> {
        this.catalogRead ??= readJson<Catalog>(this.adapter, `${this.base}/catalog.json`).catch((error) => {
            this.catalogRead = undefined;
            throw error;
        });
        const normalized = query.toLowerCase();
        const words = normalized.split(/\s+/);
        const exact: Entity[] = [];
        const partial: Entity[] = [];
        for (const [qualified, node] of await this.catalogRead) {
            const name = node.name.toLowerCase();
            const path = node.path.toLowerCase();
            if (name === normalized || path === normalized) {
                if (exact.length < PAGE) exact.push(node);
            } else if (partial.length < PAGE && words.every((word) => `${name} ${path} ${qualified.toLowerCase()}`.includes(word))) {
                partial.push(node);
            }
        }
        return exact.concat(partial).slice(0, PAGE);
    }

    async history(id: string): Promise<HistoryEvent[]> {
        if (!this.meta.history) return [];
        this.historyRead ??= readJson<History>(this.adapter, `${this.base}/history.json`).catch((error) => {
            this.historyRead = undefined;
            throw error;
        });
        const { attached, records } = await this.historyRead;
        return (attached[id] ?? []).map((key) => records[key]).filter(Boolean);
    }

    // ---- v2 Explorer methods ----
    async explorerMeta(): Promise<ExplorerMeta> {
        this.explorerMetaRead ??= readJson<ExplorerMeta>(this.adapter, `${this.base}/explorer-meta.json`);
        return this.explorerMetaRead;
    }

    async explorerGlobal(): Promise<{ nodes: ExplorerNode[]; edges: ExplorerEdge[] }> {
        this.explorerGlobalRead ??= readJson<{ nodes: ExplorerNode[]; edges: ExplorerEdge[] }>(
            this.adapter, `${this.base}/explorer-global.json`,
        );
        const data = await this.explorerGlobalRead;
        for (const n of data.nodes) this.nodeCache.set(n.id, n);
        return data;
    }

    async explorerGitHistory(): Promise<GitHistoryIndex | null> {
        try {
            this.explorerGitRead ??= readJson<GitHistoryIndex>(this.adapter, `${this.base}/explorer-git-history.json`);
            return await this.explorerGitRead;
        } catch {
            return null; // Backward compatible with older v2 snapshots lacking explorer-git-history.json
        }
    }

    async explorerSearchIndex(): Promise<ExplorerSearchItem[]> {
        this.explorerSearchRead ??= readJson<ExplorerSearchItem[]>(this.adapter, `${this.base}/explorer-search.json`);
        const index = await this.explorerSearchRead;
        if (this.shardById.size === 0) {
            for (const item of index) this.shardById.set(item.id, item.shard);
        }
        return index;
    }

    async explorerTimeline(): Promise<TimelineEntry[]> {
        this.explorerTimelineRead ??= readJson<TimelineEntry[]>(this.adapter, `${this.base}/explorer-timeline.json`);
        return this.explorerTimelineRead;
    }

    async explorerUnassigned(): Promise<UnassignedData> {
        this.explorerUnassignedRead ??= readJson<UnassignedData>(this.adapter, `${this.base}/explorer-unassigned.json`);
        return this.explorerUnassignedRead;
    }

    private async shardKeyFor(id: string): Promise<string | undefined> {
        if (this.shardById.has(id)) return this.shardById.get(id);
        await this.explorerSearchIndex();
        return this.shardById.get(id);
    }

    async getNode(id: string): Promise<ExplorerNode | undefined> {
        if (this.nodeCache.has(id)) return this.nodeCache.get(id);
        const sk = await this.shardKeyFor(id);
        if (!sk || !SHARD.test(sk)) return undefined;
        const map = await this.shard<Record<string, ExplorerNode>>(`explorer-nodes-${sk}.json`);
        for (const [nid, node] of Object.entries(map)) this.nodeCache.set(nid, node);
        return map[id];
    }

    async getNodesBatch(ids: string[]): Promise<ExplorerNode[]> {
        const missing: string[] = [];
        const result: ExplorerNode[] = [];
        const seen = new Set<string>();
        for (const id of ids) {
            if (seen.has(id)) continue;
            seen.add(id);
            const cached = this.nodeCache.get(id);
            if (cached) result.push(cached);
            else missing.push(id);
        }
        if (missing.length) {
            const byShard = new Map<string, string[]>();
            for (const id of missing) {
                const sk = await this.shardKeyFor(id);
                if (!sk || !SHARD.test(sk)) continue;
                const list = byShard.get(sk) ?? [];
                list.push(id);
                byShard.set(sk, list);
            }
            await Promise.all([...byShard.entries()].map(async ([sk, wanted]) => {
                const map = await this.shard<Record<string, ExplorerNode>>(`explorer-nodes-${sk}.json`);
                for (const [nid, node] of Object.entries(map)) this.nodeCache.set(nid, node);
                for (const id of wanted) {
                    if (map[id]) result.push(map[id]);
                }
            }));
        }
        return result;
    }

    async getIncidentEdges(id: string): Promise<ExplorerEdge[]> {
        const sk = await this.shardKeyFor(id);
        if (!sk || !SHARD.test(sk)) return [];
        const meta = await this.explorerMeta();
        if (!meta.edgeShards.includes(sk)) return [];
        const map = await this.shard<Record<string, ExplorerEdge[]>>(`explorer-edges-${sk}.json`);
        return map[id] ?? [];
    }

    async searchAll(query: string, limit = 24): Promise<ExplorerSearchItem[]> {
        const q = query.trim().toLowerCase().replace(/\\/g, "/");
        if (!q) return [];
        const words = q.split(/\s+/);
        const index = await this.explorerSearchIndex();
        const exact: ExplorerSearchItem[] = [];
        const partial: ExplorerSearchItem[] = [];
        for (const item of index) {
            const hay = `${item.label} ${item.path ?? ""} ${item.kind} ${item.layer}`.toLowerCase();
            if (item.label.toLowerCase() === q || (item.path ?? "").toLowerCase() === q) {
                if (exact.length < limit) exact.push(item);
            } else if (partial.length < limit && words.every((w) => hay.includes(w))) {
                partial.push(item);
            }
        }
        return exact.concat(partial).slice(0, limit);
    }

    async expandNeighborhood(
        seedIds: string[],
        maxDepth: number,
        allowedLayers: Set<LayerKey>,
        nodeLimit: number,
    ): Promise<{ nodes: ExplorerNode[]; edges: ExplorerEdge[]; truncated: boolean }> {
        const nodeIds = new Set<string>();
        const edgeMap = new Map<string, ExplorerEdge>();
        let frontier = seedIds.filter(Boolean);
        let truncated = false;
        for (const sid of frontier) {
            if (nodeIds.size >= nodeLimit) { truncated = true; break; }
            nodeIds.add(sid);
        }

        for (let hop = 0; hop < maxDepth && frontier.length > 0; hop++) {
            const nextFrontier: string[] = [];
            const batch = frontier.slice(0, 120);
            const incidentLists = await Promise.all(batch.map((id) => this.getIncidentEdges(id)));
            for (const list of incidentLists) {
                for (const edge of list) {
                    const peer = edge.dir === "out" ? edge.target : edge.source;
                    const clean: ExplorerEdge = {
                        id: edge.id, source: edge.source, target: edge.target,
                        kind: edge.kind, layer: edge.layer, evidenceRef: edge.evidenceRef,
                        resolutionStatus: edge.resolutionStatus, timestamp: edge.timestamp,
                        confidence: edge.confidence, label: edge.label, isInferred: edge.isInferred,
                        changeType: edge.changeType, evidenceReference: edge.evidenceReference, command: edge.command,
                    };
                    if (edgeMap.size < MAX_CANVAS_EDGES) edgeMap.set(clean.id, clean);
                    if (!nodeIds.has(peer)) {
                        if (nodeIds.size >= nodeLimit) {
                            truncated = true;
                            continue;
                        }
                        nodeIds.add(peer);
                        nextFrontier.push(peer);
                    }
                }
            }
            frontier = nextFrontier;
            if (truncated) break;
        }
        const loaded = await this.getNodesBatch([...nodeIds]);
        const filteredNodes = loaded.filter((n) => allowedLayers.has(n.layer));
        const liveIds = new Set(filteredNodes.map((n) => n.id));
        const filteredEdges = [...edgeMap.values()].filter((e) => liveIds.has(e.source) && liveIds.has(e.target));
        return { nodes: filteredNodes, edges: filteredEdges, truncated };
    }
}

function control(parent: HTMLElement, label: string, action: () => void, options: { cls?: string; title?: string } = {}) {
    const button = parent.createEl("button", { text: label, cls: options.cls, attr: { type: "button" } });
    if (options.title) {
        button.title = options.title;
        button.setAttribute("aria-label", options.title);
    }
    button.addEventListener("click", action);
    return button;
}

function entityLabel(node: Entity, project: string): string {
    return node.id === "repository" ? project : node.name;
}

async function sourcePath(root: string, path: string): Promise<string> {
    const parts = path.split("/");
    if (path.length > 1024 || /[\\:\u0000-\u001f\u007f-\u009f]/.test(path)
        || parts.some((part) => !part || part === "." || part === ".." || /[. ]$/.test(part)
            || part.toLowerCase().startsWith(".env") || PRIVATE_DIRS.has(part.toLowerCase()))
        || PRIVATE_FILES.test(parts[parts.length - 1])) throw new Error("This source path cannot be opened.");
    const base = await realpath(root);
    if (relative(root, base) !== "") throw new Error("The connected source folder has moved or been redirected.");
    let pathOnDisk = base;
    for (const part of parts) {
        pathOnDisk = join(pathOnDisk, part);
        if ((await lstat(pathOnDisk)).isSymbolicLink()) throw new Error("Redirected source files cannot be opened.");
    }
    const local = await realpath(pathOnDisk);
    const rest = relative(base, local);
    if (!rest || rest === ".." || rest.startsWith(`..${sep}`) || isAbsolute(rest) || relative(pathOnDisk, local) !== "") {
        throw new Error("The source file is outside the connected folder or has been redirected.");
    }
    return local;
}

class TraceGraphPlugin extends Plugin {
    private roots: Record<string, string> = {};
    settings: ExplorerSettings = defaultSettings();

    async onload() {
        const stored = (await this.loadData()) as { roots?: Record<string, string>; settings?: unknown } | null;
        this.roots = stored?.roots ?? {};
        this.settings = mergeSettings(stored?.settings);
        this.registerView(VIEW, (leaf) => new GraphView(leaf, this));
        this.addCommand({ id: "open", name: "Open TRACE Memory Explorer", callback: () => { void this.activate(); } });
        this.addRibbonIcon("git-fork", "Open TRACE Memory Explorer", () => { void this.activate(); });
    }

    private async activate() {
        try {
            const leaf = this.app.workspace.getLeavesOfType(VIEW)[0] ?? this.app.workspace.getLeaf("tab");
            if (leaf.getViewState().type !== VIEW) await leaf.setViewState({ type: VIEW, active: true });
            await this.app.workspace.revealLeaf(leaf);
        } catch {
            new Notice("TRACE Memory Explorer could not open.");
        }
    }

    async saveSettings(settings: ExplorerSettings) {
        this.settings = mergeSettings(settings);
        await this.saveData({ roots: this.roots, settings: this.settings });
    }

    sourceRoot(project: string) {
        return typeof this.roots[project] === "string" ? this.roots[project] : "";
    }

    async connectSource(project: string, input: string) {
        const root = input.trim();
        if (!PROJECT.test(project) || !isAbsolute(root) || root.startsWith("\\\\") || root.startsWith("//")) {
            throw new Error("Enter an absolute path on this computer.");
        }
        const local = await realpath(root);
        if (!(await lstat(local)).isDirectory() || local === resolve(local, "..")) throw new Error("Choose a repository folder.");
        const roots = { ...this.roots, [project]: local };
        await this.saveData({ roots, settings: this.settings });
        this.roots = roots;
    }

    async readSource(project: string, relPath: string, openable: boolean) {
        const root = this.sourceRoot(project);
        if (!root || !openable) throw new Error("Source is unavailable.");
        const local = await sourcePath(root, relPath);
        const before = await lstat(local);
        if (!before.isFile() || before.size > MAX_SOURCE) throw new Error("Source preview needs a regular text file up to 256 KB.");
        const handle = await open(local, "r");
        try {
            const info = await handle.stat();
            const checked = await lstat(await sourcePath(root, relPath));
            if (!info.isFile() || info.ino !== checked.ino || info.dev !== checked.dev || info.size > MAX_SOURCE) {
                throw new Error("Source preview needs a regular text file up to 256 KB.");
            }
            const bytes = Buffer.alloc(MAX_SOURCE + 1);
            const { bytesRead } = await handle.read(bytes, 0, bytes.length, 0);
            if (bytesRead > MAX_SOURCE || bytes.subarray(0, bytesRead).includes(0)) throw new Error("This file cannot be previewed as text.");
            return new TextDecoder("utf-8", { fatal: true }).decode(bytes.subarray(0, bytesRead));
        } finally {
            await handle.close();
        }
    }
}

class GraphView extends ItemView {
    private state = initial();
    private data?: Snapshot;
    private expMeta?: ExplorerMeta;
    private gitIndex: GitHistoryIndex | null = null;
    private gitCommitLimit = 50;
    private adapter?: FileSystemAdapter;
    private epoch = 0;
    private inspectorEpoch = 0;
    private loadEpoch = 0;
    private searchEpoch = 0;
    private searchTimer?: number;
    private saveSettingsTimer?: number;
    private pages = new Map<string, number>();
    private linkPage = 0;
    private lastRefreshAt = "";
    private staleOnDisk = false;

    // Filter state
    private layers = new Set<LayerKey>(["structural"]);
    private relGroups = new Set<RelGroupKey>(["dependencies", "calls", "decisions", "evidence", "supersession", "relocation", "conflicts"]);
    private statusFilters = new Set<StatusFilterKey>();
    private dateFrom = "";
    private dateTo = "";
    private sessionFilter = "";
    private expandedNodes = new Set<string>();
    private collapsedClusters = new Set<string>();
    private isolatedCluster: string | null = null;
    private lastRawNodes: ExplorerNode[] = [];
    private lastRawEdges: ExplorerEdge[] = [];
    private simAlpha = 1.0;
    private camAnimFrame?: number;
    private timelineOpen = false;
    private unassignedOpen = false;
    private settingsOpen = false;
    private settingsTab: SettingsTab = "display";

    // Canvas2D force-directed simulation state
    private simNodes: SimNode[] = [];
    private simNodeMap = new Map<string, SimNode>();
    private simEdges: ExplorerEdge[] = [];
    private simFrame?: number;
    private simTicks = 0;
    private camX = 0;
    private camY = 0;
    private camScale = 1;
    private hoveredId: string | null = null;
    private selectedId: string | null = null;
    private draggedNode: SimNode | null = null;
    private neighborMap = new Map<string, Set<string>>();
    private canvasEl?: HTMLCanvasElement;
    private canvasHost?: HTMLElement;
    private tooltipEl?: HTMLElement;
    private legendEl?: HTMLElement;
    private emptyOverlayEl?: HTMLElement;
    private resizeObserver?: ResizeObserver;
    private lastFrameTs = 0;
    private fpsEMA = 0;

    // Shared UI refs
    private statusStrip!: HTMLElement;
    private modeExplorerBtn!: HTMLButtonElement;
    private modeTreeBtn!: HTMLButtonElement;
    private presetBtns = new Map<PresetKey, HTMLButtonElement>();
    private explorerShell!: HTMLElement;
    private treeShell!: HTMLElement;
    private projectSelect!: HTMLSelectElement;
    private leftPanel!: HTMLElement;
    private rightPanel!: HTMLElement;
    private settingsPopover!: HTMLElement;
    private centerBarStats!: HTMLElement;
    private loadMoreBtn!: HTMLButtonElement;
    private exitIsoBtn!: HTMLButtonElement;
    private clustersContainer!: HTMLElement;
    private searchInput!: HTMLInputElement;
    private searchHits!: HTMLElement;
    private timelineDrawer!: HTMLElement;
    private unassignedContainer!: HTMLElement;
    private statsContainer!: HTMLElement;
    private layerCheckEls = new Map<LayerKey, HTMLInputElement>();
    private layerCountEls = new Map<LayerKey, HTMLElement>();
    private scopeGlobalBtn!: HTMLButtonElement;
    private scopeLocalBtn!: HTMLButtonElement;
    private zoomPctLabel!: HTMLButtonElement;
    private levelBtns = new Map<number, HTMLButtonElement>();
    private sessionSelect!: HTMLSelectElement;
    private fullBtn!: HTMLButtonElement;
    private displayBtn!: HTMLButtonElement;

    // Tree view refs (v1 preserved)
    private results!: HTMLElement;
    private message!: HTMLElement;
    private counts!: HTMLElement;
    private breadcrumbs!: HTMLElement;
    private viewport!: HTMLElement;
    private canvas!: HTMLElement;
    private inspector!: HTMLElement;
    private cross!: HTMLInputElement;
    private zoomLabel!: HTMLElement;

    constructor(leaf: WorkspaceLeaf, private plugin: TraceGraphPlugin) { super(leaf); }

    private get cfg(): ExplorerSettings { return this.plugin.settings; }

    getViewType() { return VIEW; }
    getDisplayText() { return "TRACE Memory Explorer"; }
    getIcon() { return "git-fork"; }
    getState() { return { ...this.state, expanded: this.state.expanded.slice(-MAX_VISIBLE_TREE) }; }

    async setState(state: Partial<ViewState>, result: Parameters<ItemView["setState"]>[1]) {
        const preset: PresetKey = state.preset === "memory" || state.preset === "evolution" || state.preset === "complete"
            ? state.preset : "architecture";
        this.state = {
            ...initial(), ...state,
            mode: state.mode === "tree" ? "tree" : "explorer",
            preset,
            expanded: Array.isArray(state.expanded) ? state.expanded.filter((id) => ID.test(id)).slice(-MAX_VISIBLE_TREE) : [],
            zoom: Number.isFinite(state.zoom) ? Math.max(0.25, Math.min(3.5, state.zoom!)) : 1,
            level: Number.isInteger(state.level) ? Math.max(1, Math.min(5, state.level!)) : 1,
            depth: Number.isInteger(state.depth) ? Math.max(1, Math.min(5, state.depth!)) : 2,
            rightOpen: Boolean(state.inspectorPinned && state.rightOpen),
            fullCanvas: false,
        };
        await super.setState(state, result);
        if (this.adapter && this.projectSelect) await this.loadGraph();
    }

    async onOpen() {
        const root = this.contentEl;
        root.empty();
        root.addClass("trace-graph");
        if (!(this.app.vault.adapter instanceof FileSystemAdapter)) {
            root.setText("TRACE Memory Explorer needs a local desktop vault.");
            return;
        }
        this.adapter = this.app.vault.adapter;
        this.buildChrome(root);
        this.buildExplorerShell(root);
        this.buildTreeShell(root);
        this.installKeyboard();
        this.syncPresetLayerState("architecture", false);
        this.applyModeVisibility();
        await this.loadGraph();
    }

    async onClose() {
        this.cancelSim();
        if (this.camAnimFrame !== undefined) { window.cancelAnimationFrame(this.camAnimFrame); this.camAnimFrame = undefined; }
        if (this.searchTimer) window.clearTimeout(this.searchTimer);
        if (this.saveSettingsTimer) window.clearTimeout(this.saveSettingsTimer);
        this.resizeObserver?.disconnect();
        this.epoch++;
        this.inspectorEpoch++;
        this.loadEpoch++;
        this.searchEpoch++;
        this.data = undefined;
        this.adapter = undefined;
        this.contentEl.empty();
    }

    private queueSaveSettings() {
        if (this.saveSettingsTimer) window.clearTimeout(this.saveSettingsTimer);
        this.saveSettingsTimer = window.setTimeout(() => {
            void this.plugin.saveSettings(this.cfg);
        }, 160);
    }

    private recordMetrics(extra: Record<string, number | string> = {}) {
        const perfMem = (performance as unknown as { memory?: { usedJSHeapSize: number } }).memory;
        const heapMB = perfMem ? Math.round((perfMem.usedJSHeapSize / (1024 * 1024)) * 10) / 10 : null;
        (window as unknown as { __TRACE_METRICS?: Record<string, unknown> }).__TRACE_METRICS = {
            ...((window as unknown as { __TRACE_METRICS?: Record<string, unknown> }).__TRACE_METRICS ?? {}),
            visibleNodes: this.simNodes.length,
            visibleEdges: this.simEdges.length,
            totalExportedNodes: this.expMeta?.nodeCount ?? 0,
            totalReachableCommits: this.expMeta?.totalReachableCommits ?? 0,
            exportedGitCommits: this.expMeta?.exportedGitCommits ?? 0,
            camScale: Math.round(this.camScale * 1000) / 1000,
            fps: Math.round(this.fpsEMA * 10) / 10,
            heapMB,
            preset: this.state.preset,
            ...extra,
        };
    }

    private buildChrome(root: HTMLElement) {
        const bar = root.createDiv({ cls: "trace-topbar" });
        const left = bar.createDiv({ cls: "trace-topbar-group" });
        left.createSpan({ cls: "trace-brand", text: "TRACE Explorer" });

        const presetBar = left.createDiv({ cls: "trace-preset-bar", attr: { role: "tablist", "aria-label": "Exploration presets" } });
        const presets: [PresetKey, string, string][] = [
            ["architecture", "Architecture", "Repository structure, directories, files, and dependencies"],
            ["memory", "Memory", "Decisions, investigations, transcript sessions, and supporting evidence"],
            ["evolution", "Evolution", "Git commits, changed files, renames, and superseded decisions"],
            ["complete", "Complete", "All layers with bounded progressive disclosure"],
        ];
        for (const [key, label, title] of presets) {
            const btn = control(presetBar, label, () => this.applyPreset(key), { title });
            this.presetBtns.set(key, btn);
        }

        const modeSwitch = left.createDiv({ cls: "trace-mode-switch" });
        this.modeExplorerBtn = control(modeSwitch, "Explorer", () => this.switchMode("explorer"), { title: "Interactive force-directed graph" });
        this.modeTreeBtn = control(modeSwitch, "Tree", () => this.switchMode("tree"), { title: "Hierarchical structural tree view" });

        const right = bar.createDiv({ cls: "trace-topbar-group" });
        control(right, "Filters", () => {
            this.state.fullCanvas = false;
            this.state.leftOpen = !this.state.leftOpen;
            this.applyPanelClasses();
        }, { title: "Toggle filter panel" });
        this.displayBtn = control(right, "Display & Forces", () => {
            this.settingsOpen = !this.settingsOpen;
            this.settingsPopover.hidden = !this.settingsOpen;
            this.displayBtn.toggleClass("is-active", this.settingsOpen);
            if (this.settingsOpen) this.renderSettingsPopover();
        }, { title: "Open Display, Forces & Performance settings" });
        control(right, "Timeline", () => {
            this.state.fullCanvas = false;
            this.timelineOpen = !this.timelineOpen;
            this.timelineDrawer.hidden = !this.timelineOpen;
            this.applyPanelClasses();
            if (this.timelineOpen) void this.renderTimeline();
        }, { title: "Toggle chronological timeline" });
        this.fullBtn = control(right, "Full", () => {
            this.state.fullCanvas = !this.state.fullCanvas;
            this.applyPanelClasses();
        }, { title: "Toggle full-canvas mode (F11)" });
        control(right, "Refresh", () => { void this.loadGraph(); }, { title: "Reload snapshot from vault" });

        this.statusStrip = root.createDiv({ cls: "trace-status-strip", attr: { role: "status", hidden: "" } });
    }

    private buildExplorerShell(root: HTMLElement) {
        this.explorerShell = root.createDiv({ cls: "trace-explorer-shell" });
        this.leftPanel = this.explorerShell.createEl("aside", { cls: "trace-panel trace-panel-left", attr: { "aria-label": "Graph filters" } });

        // Project Selector
        const projSec = this.leftPanel.createDiv({ cls: "trace-section" });
        projSec.createDiv({ cls: "trace-section-title", text: "Project" });
        const projRow = projSec.createDiv({ cls: "trace-field-row" });
        this.projectSelect = projRow.createEl("select", { attr: { "aria-label": "TRACE project" } });
        this.projectSelect.addEventListener("change", () => {
            const mode = this.state.mode;
            const preset = this.state.preset;
            this.state = { ...initial(this.projectSelect.value), mode, preset };
            this.gitCommitLimit = 50;
            this.expandedNodes.clear();
            this.selectedId = null;
            this.pages.clear();
            this.linkPage = 0;
            this.save();
            void this.loadGraph();
        });

        // Search
        const searchSec = this.leftPanel.createDiv({ cls: "trace-section" });
        searchSec.createDiv({ cls: "trace-section-title", text: "Search (/)" });
        const searchRow = searchSec.createDiv({ cls: "trace-field-row" });
        this.searchInput = searchRow.createEl("input", {
            type: "search",
            placeholder: "Files, symbols, commits, decisions…",
            attr: { "aria-label": "Search engineering memory", maxlength: "240" },
        });
        this.searchInput.addEventListener("input", () => {
            if (this.searchTimer) window.clearTimeout(this.searchTimer);
            this.searchTimer = window.setTimeout(() => { void this.runExplorerSearch(this.searchInput.value); }, 150);
        });
        this.searchHits = searchSec.createDiv({ cls: "trace-search-hits", attr: { hidden: "" } });

        // Layers
        const layerSec = this.leftPanel.createDiv({ cls: "trace-section" });
        layerSec.createDiv({ cls: "trace-section-title", text: "Layers" });
        const layerList = layerSec.createDiv({ cls: "trace-check-list" });
        const layerDefs: [LayerKey, string, string][] = [
            ["structural", "Structural", "is-circle"],
            ["episodic", "Episodic", "is-diamond"],
            ["transcript", "Transcripts", "is-circle"],
            ["git", "Git history", "is-hex"],
            ["historical", "Historical refs", "is-dashed"],
        ];
        for (const [key, label, shape] of layerDefs) {
            const row = layerList.createEl("label", { cls: "trace-check-item" });
            const wrap = row.createSpan({ cls: "trace-check-label" });
            const cb = wrap.createEl("input", { type: "checkbox" });
            cb.checked = this.layers.has(key);
            cb.addEventListener("change", () => {
                if (cb.checked) this.layers.add(key);
                else this.layers.delete(key);
                void this.refreshExplorerGraph();
            });
            this.layerCheckEls.set(key, cb);
            const sw = wrap.createSpan({ cls: `trace-swatch ${shape}` });
            sw.style.background = this.cfg.display.layerColors[key];
            wrap.appendText(label);
            const pill = row.createSpan({ cls: "trace-count-pill", text: "0" });
            this.layerCountEls.set(key, pill);
        }

        // Progressive Expansion Level
        const expSec = this.leftPanel.createDiv({ cls: "trace-section" });
        expSec.createDiv({ cls: "trace-section-title", text: "Expansion Level" });
        const levelRow = expSec.createDiv({ cls: "trace-level-row" });
        for (let lv = 1; lv <= 5; lv++) {
            const btn = control(levelRow, `L${lv}`, () => this.setLevel(lv), { title: `Expansion level ${lv}` });
            if (lv === this.state.level) btn.addClass("is-active");
            this.levelBtns.set(lv, btn);
        }
        const depthTitle = expSec.createDiv({ cls: "trace-section-title", text: `Hop Depth · ${this.state.depth}` });
        depthTitle.style.marginTop = "8px";
        const depthSlider = expSec.createEl("input", {
            type: "range", attr: { min: "1", max: "5", step: "1", value: String(this.state.depth), "aria-label": "Connection hop depth" },
        });
        depthSlider.addEventListener("input", () => {
            this.state.depth = Number(depthSlider.value);
            depthTitle.setText(`Hop Depth · ${this.state.depth}`);
            void this.refreshExplorerGraph();
        });

        // Relationship Filters
        const relSec = this.leftPanel.createDiv({ cls: "trace-section" });
        relSec.createDiv({ cls: "trace-section-title", text: "Relationships" });
        const relList = relSec.createDiv({ cls: "trace-check-list" });
        const relDefs: [RelGroupKey, string][] = [
            ["dependencies", "Dependencies"],
            ["calls", "Calls & references"],
            ["decisions", "Engineering decisions"],
            ["evidence", "Evidence & commits"],
            ["supersession", "Supersession"],
            ["relocation", "Relocation"],
            ["conflicts", "Conflicts"],
        ];
        for (const [key, label] of relDefs) {
            const row = relList.createEl("label", { cls: "trace-check-item" });
            const wrap = row.createSpan({ cls: "trace-check-label" });
            const cb = wrap.createEl("input", { type: "checkbox" });
            cb.checked = this.relGroups.has(key);
            cb.addEventListener("change", () => {
                if (cb.checked) this.relGroups.add(key);
                else this.relGroups.delete(key);
                this.drawCanvas();
            });
            wrap.appendText(label);
        }

        // Status Filters
        const stSec = this.leftPanel.createDiv({ cls: "trace-section" });
        stSec.createDiv({ cls: "trace-section-title", text: "Status Filter" });
        const stList = stSec.createDiv({ cls: "trace-check-list" });
        const stDefs: [StatusFilterKey, string][] = [
            ["current", "Current evidence"],
            ["changed", "Changed evidence"],
            ["superseded", "Superseded decisions"],
            ["unresolved", "Unresolved refs"],
            ["ambiguous", "Ambiguous relations"],
        ];
        for (const [key, label] of stDefs) {
            const row = stList.createEl("label", { cls: "trace-check-item" });
            const wrap = row.createSpan({ cls: "trace-check-label" });
            const cb = wrap.createEl("input", { type: "checkbox" });
            cb.addEventListener("change", () => {
                if (cb.checked) this.statusFilters.add(key);
                else this.statusFilters.delete(key);
                void this.refreshExplorerGraph();
            });
            wrap.appendText(label);
        }

        // Time & Session Controls
        const timeSec = this.leftPanel.createDiv({ cls: "trace-section" });
        timeSec.createDiv({ cls: "trace-section-title", text: "Time & Session" });
        const dateGrid = timeSec.createDiv({ cls: "trace-date-grid" });
        const fromInput = dateGrid.createEl("input", { type: "date", attr: { "aria-label": "From date" } });
        const toInput = dateGrid.createEl("input", { type: "date", attr: { "aria-label": "To date" } });
        fromInput.addEventListener("change", () => { this.dateFrom = fromInput.value; void this.refreshExplorerGraph(); });
        toInput.addEventListener("change", () => { this.dateTo = toInput.value; void this.refreshExplorerGraph(); });
        const sessRow = timeSec.createDiv({ cls: "trace-field-row" });
        sessRow.style.marginTop = "4px";
        this.sessionSelect = sessRow.createEl("select", { attr: { "aria-label": "Filter by session" } });
        this.sessionSelect.createEl("option", { text: "All sessions", value: "" });
        this.sessionSelect.addEventListener("change", () => {
            this.sessionFilter = this.sessionSelect.value;
            void this.refreshExplorerGraph();
        });

        // Semantic Clusters (expand / collapse / isolate — zero fabricated edges)
        const clSec = this.leftPanel.createDiv({ cls: "trace-section" });
        const clTitle = clSec.createDiv({ cls: "trace-section-title", text: "Clusters" });
        control(clTitle, "Expand all", () => {
            this.collapsedClusters.clear();
            this.isolatedCluster = null;
            this.applyClusterProjection();
        });
        this.clustersContainer = clSec.createDiv({ cls: "trace-search-hits" });

        // Unassigned Memories
        const uaSec = this.leftPanel.createDiv({ cls: "trace-section" });
        const uaTitle = uaSec.createDiv({ cls: "trace-section-title", text: "Unassigned" });
        control(uaTitle, "Toggle", () => {
            this.unassignedOpen = !this.unassignedOpen;
            this.unassignedContainer.hidden = !this.unassignedOpen;
            if (this.unassignedOpen) void this.renderUnassigned();
        });
        this.unassignedContainer = uaSec.createDiv({ cls: "trace-search-hits", attr: { hidden: "" } });

        // Stats
        const statSec = this.leftPanel.createDiv({ cls: "trace-section" });
        statSec.createDiv({ cls: "trace-section-title", text: "Snapshot Stats" });
        this.statsContainer = statSec.createDiv({ cls: "trace-stats-grid" });

        // Center Canvas Area
        const center = this.explorerShell.createDiv({ cls: "trace-center" });
        const cbar = center.createDiv({ cls: "trace-canvas-bar" });
        const cLeft = cbar.createDiv({ cls: "trace-topbar-group" });
        this.scopeGlobalBtn = control(cLeft, "Global", () => {
            this.state.scope = "global";
            this.state.focusId = null;
            this.updateScopeButtons();
            void this.refreshExplorerGraph();
        }, { title: "Preset global graph" });
        this.scopeLocalBtn = control(cLeft, "Local", () => {
            const target = this.selectedId ?? this.state.focusId;
            if (target) {
                this.state.scope = "local";
                this.state.focusId = target;
                this.updateScopeButtons();
                void this.refreshExplorerGraph();
            }
        }, { title: "Local neighborhood around selected node" });
        this.centerBarStats = cLeft.createSpan({ cls: "trace-count-pill", text: "" });
        this.loadMoreBtn = control(cLeft, "Load more commits", () => {
            this.gitCommitLimit += 50;
            void this.refreshExplorerGraph();
        }, { title: "Load next page of Git commits" });
        this.loadMoreBtn.hidden = true;
        this.exitIsoBtn = control(cLeft, "Exit isolation", () => {
            this.isolatedCluster = null;
            this.applyClusterProjection();
        }, { cls: "trace-isolation-chip", title: "Show all clusters" });
        this.exitIsoBtn.hidden = true;

        const cRight = cbar.createDiv({ cls: "trace-topbar-group" });
        control(cRight, "−", () => this.zoomCamera(0.82), { title: "Zoom out" });
        this.zoomPctLabel = control(cRight, "100%", () => this.fitToView(), { title: "Fit graph to view (f)" });
        control(cRight, "+", () => this.zoomCamera(1.22), { title: "Zoom in" });
        control(cRight, "Fit", () => this.fitToView(), { title: "Fit graph to view (f)" });
        control(cRight, "Reset", () => this.reseedLayout(), { title: "Reset force-directed layout (r)" });

        this.canvasHost = center.createDiv({ cls: "trace-canvas-host", attr: { tabindex: "0", "aria-label": "Interactive engineering memory graph" } });
        this.canvasEl = this.canvasHost.createEl("canvas");
        this.tooltipEl = this.canvasHost.createDiv({ cls: "trace-tooltip", attr: { hidden: "" } });
        this.emptyOverlayEl = this.canvasHost.createDiv({ cls: "trace-empty-overlay", attr: { hidden: "" } });
        this.legendEl = this.canvasHost.createDiv({ cls: "trace-legend" });
        this.installCanvasInteractions();

        this.timelineDrawer = center.createDiv({ cls: "trace-timeline-drawer", attr: { hidden: "" } });

        // Collapsible Floating Display / Forces / Performance Panel
        this.settingsPopover = this.explorerShell.createDiv({ cls: "trace-settings-popover", attr: { hidden: "", "aria-label": "Display and force settings" } });

        // Right Inspector (auto-collapsed when nothing selected!)
        this.rightPanel = this.explorerShell.createEl("aside", { cls: "trace-panel trace-panel-right", attr: { "aria-label": "Evidence inspector" } });
        this.renderEmptyInspector();
    }

    private renderEmptyInspector() {
        this.rightPanel.empty();
        const hdr = this.rightPanel.createDiv({ cls: "trace-inspector-header" });
        hdr.createSpan({ cls: "trace-section-title", text: "Inspector" });
        const btns = hdr.createDiv({ cls: "trace-topbar-group" });
        const pinBtn = control(btns, this.state.inspectorPinned ? "Pinned" : "Pin", () => {
            this.state.inspectorPinned = !this.state.inspectorPinned;
            pinBtn.toggleClass("is-active", this.state.inspectorPinned);
            pinBtn.setText(this.state.inspectorPinned ? "Pinned" : "Pin");
            this.save();
        }, { title: "Keep inspector open when no node is selected" });
        pinBtn.toggleClass("is-active", this.state.inspectorPinned);
        control(btns, "×", () => {
            this.state.rightOpen = false;
            this.state.inspectorPinned = false;
            this.applyPanelClasses();
            this.save();
        }, { title: "Close inspector" });
        this.rightPanel.createDiv({ cls: "trace-inspector-sub", text: "Select any node to inspect provenance, relationships, commits, and source." });
    }

    private renderSettingsPopover() {
        const pop = this.settingsPopover;
        pop.empty();
        const hdr = pop.createDiv({ cls: "trace-section-title" });
        hdr.createSpan({ text: "Graph Settings" });
        const hBtns = hdr.createDiv({ cls: "trace-topbar-group" });
        control(hBtns, "Reset", () => {
            this.plugin.settings = defaultSettings();
            this.queueSaveSettings();
            this.syncLayerSwatches();
            this.renderSettingsPopover();
            this.reheatAndDraw(140);
        }, { title: "Reset all display, force, and performance settings to defaults" });
        control(hBtns, "×", () => {
            this.settingsOpen = false;
            pop.hidden = true;
            this.displayBtn.removeClass("is-active");
        });

        const tabs = pop.createDiv({ cls: "trace-settings-tabs" });
        for (const [k, label] of [["display", "Display"], ["colours", "Colours"], ["forces", "Forces"]] as [SettingsTab, string][]) {
            const tb = control(tabs, label, () => {
                this.settingsTab = k;
                this.renderSettingsPopover();
            });
            tb.toggleClass("is-active", this.settingsTab === k);
        }

        const addSlider = (label: string, value: number, min: number, max: number, step: number, fmt: (v: number) => string, onChange: (v: number) => void) => {
            const row = pop.createDiv({ cls: "trace-slider-row" });
            const head = row.createDiv({ cls: "trace-slider-head" });
            head.createSpan({ text: label });
            const valEl = head.createSpan({ cls: "trace-slider-val", text: fmt(value) });
            const input = row.createEl("input", { type: "range", attr: { min: String(min), max: String(max), step: String(step), value: String(value), "aria-label": label } });
            input.addEventListener("input", () => {
                const v = Number(input.value);
                valEl.setText(fmt(v));
                onChange(v);
                this.queueSaveSettings();
            });
        };

        const addToggle = (label: string, checked: boolean, onChange: (v: boolean) => void) => {
            const row = pop.createEl("label", { cls: "trace-check-item" });
            const wrap = row.createSpan({ cls: "trace-check-label" });
            const cb = wrap.createEl("input", { type: "checkbox" });
            cb.checked = checked;
            cb.addEventListener("change", () => {
                onChange(cb.checked);
                this.queueSaveSettings();
            });
            wrap.appendText(label);
        };

        if (this.settingsTab === "display") {
            const d = this.cfg.display;
            const p = this.cfg.performance;
            addSlider("Node size", d.nodeSize, 0.5, 2.0, 0.05, (v) => `${v.toFixed(2)}×`, (v) => { d.nodeSize = v; this.updateRadii(); this.drawCanvas(); });
            addSlider("Node spacing", d.nodeSpacing, 2, 48, 1, (v) => `${v}px`, (v) => { d.nodeSpacing = v; this.reheatAndDraw(60); });
            addSlider("Edge thickness", d.edgeThickness, 0.4, 2.5, 0.1, (v) => `${v.toFixed(1)}px`, (v) => { d.edgeThickness = v; this.drawCanvas(); });
            addSlider("Edge opacity", d.edgeOpacity, 0.1, 1.0, 0.05, (v) => `${Math.round(v * 100)}%`, (v) => { d.edgeOpacity = v; this.drawCanvas(); });
            addSlider("Label size", d.labelSize, 9, 16, 1, (v) => `${v}px`, (v) => { d.labelSize = v; this.drawCanvas(); });
            addSlider("Label visibility", d.labelThreshold, 0.25, 1.5, 0.05, (v) => `${Math.round(v * 100)}%`, (v) => { d.labelThreshold = v; this.drawCanvas(); });
            addSlider("Max visible nodes", p.maxVisibleNodes, 60, 1000, 20, (v) => String(Math.round(v)), (v) => {
                p.maxVisibleNodes = Math.round(v);
                void this.refreshExplorerGraph();
            });

            const bgRow = pop.createDiv({ cls: "trace-field-row" });
            bgRow.createSpan({ cls: "trace-slider-head", text: "Background" });
            const bgSel = bgRow.createEl("select", { attr: { "aria-label": "Canvas background" } });
            for (const [val, lbl] of [
                ["theme", "Follow theme"],
                ["#0f1115", "Obsidian (#0f1115)"],
                ["#141518", "Graphite (#141518)"],
                ["#1b1f26", "Slate (#1b1f26)"],
                ["#f8fafc", "Paper (#f8fafc)"],
            ]) bgSel.createEl("option", { text: lbl, value: val });
            bgSel.value = d.background;
            bgSel.addEventListener("change", () => { d.background = bgSel.value; this.queueSaveSettings(); this.drawCanvas(); });

            addToggle("Size by connectivity", d.sizeByConnectivity, (v) => { d.sizeByConnectivity = v; this.updateRadii(); this.drawCanvas(); });
            addToggle("Highlight neighbors", d.highlightNeighbors, (v) => { d.highlightNeighbors = v; this.drawCanvas(); });
            addToggle("Adaptive rendering", p.adaptiveRendering, (v) => { p.adaptiveRendering = v; this.drawCanvas(); });
            addToggle("Reduced motion", p.reducedMotion, (v) => { p.reducedMotion = v; if (v) this.cancelSim(); });
        } else if (this.settingsTab === "colours") {
            const tc = this.cfg.display.typeColors;
            const note = pop.createDiv({ cls: "trace-inspector-sub" });
            note.setText("Node type colours (fills) are separate from status rings (verified / superseded).");
            const cGrid = pop.createDiv({ cls: "trace-color-grid" });
            const typeDefs: [NodeTypeKey, string][] = [
                ["repository", "Repository"],
                ["directory", "Directory"],
                ["file", "File"],
                ["symbol", "Fn / Class"],
                ["decision", "Decision"],
                ["finding", "Finding"],
                ["transcript", "Transcript"],
                ["git_commit", "Git commit"],
                ["verified_evidence", "Verified ring"],
                ["superseded", "Superseded ring"],
                ["unresolved", "Unresolved"],
            ];
            for (const [k, lbl] of typeDefs) {
                const it = cGrid.createDiv({ cls: "trace-color-item" });
                it.createSpan({ text: lbl });
                const picker = it.createEl("input", { type: "color", attr: { value: tc[k], "aria-label": `${lbl} color` } });
                picker.addEventListener("input", () => {
                    tc[k] = picker.value;
                    if (k === "file") this.cfg.display.layerColors.structural = picker.value;
                    if (k === "decision") this.cfg.display.layerColors.episodic = picker.value;
                    if (k === "transcript") this.cfg.display.layerColors.transcript = picker.value;
                    if (k === "git_commit") this.cfg.display.layerColors.git = picker.value;
                    if (k === "unresolved") this.cfg.display.layerColors.historical = picker.value;
                    this.syncLayerSwatches();
                    this.drawCanvas();
                    this.updateContextualLegend();
                    this.queueSaveSettings();
                });
            }
            const themeRow = pop.createDiv({ cls: "trace-actions" });
            control(themeRow, "Dark palette", () => {
                this.cfg.display.typeColors = { ...DARK_TYPE_COLORS };
                this.syncLayerSwatches();
                this.renderSettingsPopover();
                this.drawCanvas();
                this.updateContextualLegend();
                this.queueSaveSettings();
            });
            control(themeRow, "Light palette", () => {
                this.cfg.display.typeColors = { ...LIGHT_TYPE_COLORS };
                this.syncLayerSwatches();
                this.renderSettingsPopover();
                this.drawCanvas();
                this.updateContextualLegend();
                this.queueSaveSettings();
            });
        } else {
            const f = this.cfg.forces;
            addSlider("Center force", f.centerForce, 0.005, 0.08, 0.002, (v) => v.toFixed(3), (v) => { f.centerForce = v; this.reheatAndDraw(90); });
            addSlider("Repulsion", f.repulsion, 800, 12000, 200, (v) => String(Math.round(v)), (v) => { f.repulsion = v; this.reheatAndDraw(90); });
            addSlider("Link strength", f.linkStrength, 0.01, 0.15, 0.005, (v) => v.toFixed(3), (v) => { f.linkStrength = v; this.reheatAndDraw(90); });
            addSlider("Link distance", f.linkDistance, 40, 220, 5, (v) => `${v}px`, (v) => { f.linkDistance = v; this.reheatAndDraw(90); });
            addToggle("Collision avoidance", f.collisionAvoidance, (v) => { f.collisionAvoidance = v; this.reheatAndDraw(70); });
            addSlider("Collision radius", f.collisionRadius, 2, 48, 1, (v) => `${v}px`, (v) => { f.collisionRadius = v; this.reheatAndDraw(70); });
            addSlider("Cluster separation", f.clusterSeparation, 0, 1.5, 0.05, (v) => `${v.toFixed(2)}×`, (v) => { f.clusterSeparation = v; this.reheatAndDraw(90); });
            const info = pop.createDiv({ cls: "trace-inspector-sub" });
            info.setText(`FPS: ${this.fpsEMA > 0 ? this.fpsEMA.toFixed(1) : "idle"} · Nodes: ${this.simNodes.length}/${this.expMeta?.nodeCount ?? 0}`);
        }
    }

    private resolvePalette(): { bg: string; bgIsLight: boolean; colors: Record<NodeTypeKey, string> } {
        const dCfg = this.cfg.display;
        const isLightTheme = this.contentEl.ownerDocument.body.classList.contains("theme-light") || this.contentEl.classList.contains("is-light");
        const cs = getComputedStyle(this.contentEl);
        const bg = dCfg.background !== "theme" ? dCfg.background : (cs.getPropertyValue("--trace-bg").trim() || (isLightTheme ? "#f8fafc" : "#0f1115"));
        const bgIsLight = bg.toLowerCase() === "#f5f6f8" || bg.toLowerCase() === "#f8fafc" || (dCfg.background === "theme" && isLightTheme);
        const colors: Record<NodeTypeKey, string> = { ...dCfg.typeColors };
        if (bgIsLight) {
            for (const key of NODE_TYPE_KEYS) {
                if (colors[key].toUpperCase() === DARK_TYPE_COLORS[key].toUpperCase()) {
                    colors[key] = LIGHT_TYPE_COLORS[key];
                }
            }
        }
        return { bg, bgIsLight, colors };
    }

    private syncLayerSwatches() {
        const tc = this.cfg.display.typeColors;
        const list = this.leftPanel.querySelectorAll<HTMLElement>(".trace-check-list .trace-swatch");
        const map: Record<LayerKey, string> = {
            structural: tc.file, episodic: tc.decision, transcript: tc.transcript, git: tc.git_commit, historical: tc.unresolved,
        };
        const keys: LayerKey[] = ["structural", "episodic", "transcript", "git", "historical"];
        keys.forEach((k, i) => {
            if (list[i] && k !== "historical") list[i].style.background = map[k];
        });
    }

    private updateContextualLegend() {
        const leg = this.legendEl;
        if (!leg) return;
        leg.empty();
        const presentTypes = new Set<NodeTypeKey>(this.simNodes.map((sn) => nodeTypeKey(sn.data)));
        const hasVerified = this.simNodes.some((sn) => sn.data.verification === "verified" && sn.data.layer === "episodic");
        const hasSuperseded = this.simNodes.some((sn) => sn.data.lifecycle === "superseded");
        if (presentTypes.size === 0) {
            leg.hidden = true;
            return;
        }
        leg.hidden = false;
        const { colors } = this.resolvePalette();
        const defs: [NodeTypeKey, string, string, boolean][] = [
            ["repository", "Repo", "is-square", false],
            ["directory", "Directory", "is-ring", false],
            ["file", "File", "is-circle", false],
            ["symbol", "Fn/Class", "is-circle", false],
            ["decision", "Decision", "is-diamond", false],
            ["finding", "Finding", "is-pentagon", false],
            ["transcript", "Transcript", "is-circle", false],
            ["git_commit", "Git commit", "is-hex", false],
            ["unresolved", "Unresolved", "is-dashed", false],
            ["verified_evidence", "Verified", "is-ring-status", true],
            ["superseded", "Superseded", "is-dashed-status", true],
        ];
        for (const [key, label, shape, isStatus] of defs) {
            if (isStatus) {
                if (key === "verified_evidence" && !hasVerified) continue;
                if (key === "superseded" && !hasSuperseded) continue;
            } else if (!presentTypes.has(key)) {
                continue;
            }
            const it = leg.createSpan({ cls: "trace-legend-item" });
            const sw = it.createSpan({ cls: `trace-swatch ${shape}` });
            const col = colors[key];
            if (shape === "is-ring" || shape === "is-dashed" || shape === "is-ring-status" || shape === "is-dashed-status") {
                sw.style.borderColor = col;
                sw.style.color = col;
            } else {
                sw.style.background = col;
                sw.style.color = col;
            }
            it.appendText(label);
        }
    }

    private buildTreeShell(root: HTMLElement) {
        this.treeShell = root.createDiv({ cls: "trace-tree-shell", attr: { hidden: "" } });
        const toolbar = this.treeShell.createDiv({ cls: "trace-toolbar" });
        const search = toolbar.createEl("form", { cls: "trace-search" });
        const input = search.createEl("input", {
            type: "search", placeholder: "Find a symbol or path",
            attr: { "aria-label": "Find a symbol or path", maxlength: "240" },
        });
        search.createEl("button", { text: "Find", attr: { type: "submit" } });
        search.addEventListener("submit", (event) => { event.preventDefault(); void this.searchTree(input.value); });
        const label = toolbar.createEl("label", { cls: "trace-toggle" });
        this.cross = label.createEl("input", { type: "checkbox" });
        label.appendText("Cross-links");
        this.cross.addEventListener("change", () => { this.state.cross = this.cross.checked; this.changedTree(); });
        control(toolbar, "−", () => this.zoomTree(-0.15), { title: "Zoom out" });
        this.zoomLabel = control(toolbar, "100%", () => this.zoomTree(0), { title: "Reset zoom" });
        control(toolbar, "+", () => this.zoomTree(0.15), { title: "Zoom in" });
        this.results = this.treeShell.createDiv({ cls: "trace-results", attr: { hidden: "" } });
        const navigation = this.treeShell.createDiv({ cls: "trace-navigation" });
        this.breadcrumbs = navigation.createEl("nav", { attr: { "aria-label": "Graph breadcrumbs" } });
        this.counts = navigation.createSpan({ cls: "trace-counts" });
        this.message = this.treeShell.createDiv({ cls: "trace-message", attr: { role: "status", hidden: "" } });
        const main = this.treeShell.createDiv({ cls: "trace-graph-main" });
        this.viewport = main.createDiv({ cls: "trace-viewport", attr: { tabindex: "0", "aria-label": "Code graph canvas" } });
        this.canvas = this.viewport.createDiv({ cls: "trace-canvas" });
        this.inspector = main.createEl("aside", { cls: "trace-inspector", attr: { "aria-label": "Selected entity" } });
        this.installTreePan();
    }

    private installKeyboard() {
        this.contentEl.addEventListener("keydown", (event) => {
            const target = event.target as HTMLElement | null;
            if (target && (target.tagName === "INPUT" || target.tagName === "SELECT" || target.tagName === "TEXTAREA")) {
                if (event.key === "Escape") {
                    this.searchHits.hidden = true;
                    target.blur();
                }
                return;
            }
            if (this.state.mode !== "explorer") return;
            if (event.key === "/") {
                event.preventDefault();
                this.state.fullCanvas = false;
                this.state.leftOpen = true;
                this.applyPanelClasses();
                this.searchInput.focus();
            } else if (event.key === "F11") {
                event.preventDefault();
                this.state.fullCanvas = !this.state.fullCanvas;
                this.applyPanelClasses();
            } else if (event.key === "f" || event.key === "F") {
                this.fitToView();
            } else if (event.key === "r" || event.key === "R") {
                this.reseedLayout();
            } else if (event.key === "Escape") {
                if (this.state.fullCanvas) {
                    this.state.fullCanvas = false;
                    this.applyPanelClasses();
                    return;
                }
                this.selectedId = null;
                this.searchHits.hidden = true;
                if (!this.state.inspectorPinned) {
                    this.state.rightOpen = false;
                    this.applyPanelClasses();
                }
                if (this.state.scope === "local") {
                    this.state.scope = "global";
                    this.state.focusId = null;
                    this.updateScopeButtons();
                    void this.refreshExplorerGraph();
                } else {
                    this.drawCanvas();
                }
            } else if (/^[1-5]$/.test(event.key)) {
                this.setLevel(Number(event.key));
            }
        });
    }

    private applyPanelClasses() {
        this.contentEl.toggleClass("is-fullscreen", this.state.fullCanvas);
        this.fullBtn?.toggleClass("is-active", this.state.fullCanvas);
        this.explorerShell.toggleClass("is-left-collapsed", !this.state.leftOpen || this.state.fullCanvas);
        this.explorerShell.toggleClass("is-right-collapsed", !this.state.rightOpen || this.state.fullCanvas);
        this.scheduleResize();
        window.requestAnimationFrame(() => this.fitToView());
    }

    private switchMode(mode: ViewMode) {
        this.state.mode = mode;
        this.applyModeVisibility();
        this.save();
        if (mode === "explorer") {
            this.scheduleResize();
            void this.refreshExplorerGraph();
        } else {
            this.cancelSim();
            void this.renderTree();
        }
    }

    private applyModeVisibility() {
        const exp = this.state.mode === "explorer";
        this.explorerShell.hidden = !exp;
        this.treeShell.hidden = exp;
        this.modeExplorerBtn.toggleClass("is-active", exp);
        this.modeTreeBtn.toggleClass("is-active", !exp);
        this.applyPanelClasses();
        this.updatePresetButtons();
        this.updateScopeButtons();
    }

    private updatePresetButtons() {
        for (const [k, btn] of this.presetBtns) btn.toggleClass("is-active", k === this.state.preset);
    }

    private updateScopeButtons() {
        this.scopeGlobalBtn?.toggleClass("is-active", this.state.scope === "global");
        this.scopeLocalBtn?.toggleClass("is-active", this.state.scope === "local");
    }

    private syncPresetLayerState(preset: PresetKey, refresh = true) {
        this.state.preset = preset;
        this.state.scope = "global";
        this.state.focusId = null;
        this.layers.clear();
        if (preset === "architecture") {
            this.layers.add("structural");
            this.state.level = 1;
        } else if (preset === "memory") {
            this.layers.add("episodic");
            this.layers.add("transcript");
            this.layers.add("structural");
            this.state.level = 4;
        } else if (preset === "evolution") {
            this.layers.add("git");
            this.layers.add("historical");
            this.layers.add("structural");
            this.layers.add("episodic");
            this.state.level = 5;
        } else {
            this.layers.add("structural");
            this.layers.add("episodic");
            this.layers.add("transcript");
            this.layers.add("git");
            this.layers.add("historical");
            this.state.level = 5;
        }
        for (const [k, cb] of this.layerCheckEls) cb.checked = this.layers.has(k);
        for (const [lv, btn] of this.levelBtns) btn.toggleClass("is-active", lv === this.state.level);
        this.updatePresetButtons();
        this.updateScopeButtons();
        if (refresh) {
            this.save();
            void this.refreshExplorerGraph();
        }
    }

    private applyPreset(preset: PresetKey) {
        if (this.state.mode !== "explorer") {
            this.state.mode = "explorer";
            this.applyModeVisibility();
        }
        this.syncPresetLayerState(preset, true);
    }

    private setLevel(lv: number) {
        this.state.level = lv;
        for (const [k, btn] of this.levelBtns) btn.toggleClass("is-active", k === lv);
        if (lv >= 1) this.layers.add("structural");
        if (lv >= 3) this.layers.add("episodic");
        if (lv >= 4) { this.layers.add("transcript"); this.layers.add("git"); }
        if (lv >= 5) this.layers.add("historical");
        for (const [k, cb] of this.layerCheckEls) cb.checked = this.layers.has(k);
        this.save();
        void this.refreshExplorerGraph();
    }

    private sayStatus(text: string, warning = false) {
        this.statusStrip.setText(text);
        this.statusStrip.toggleClass("is-warning", warning);
        this.statusStrip.hidden = !text;
    }

    private save() { this.app.workspace.requestSaveLayout(); }

    private async loadGraph() {
        const adapter = this.adapter;
        if (!adapter) return;
        const token = ++this.loadEpoch;
        this.epoch++;
        this.searchEpoch++;
        this.cancelSim();
        this.data = undefined;
        this.expMeta = undefined;
        this.gitIndex = null;
        this.sayStatus("Loading TRACE snapshot…");
        try {
            const listing = await adapter.exists(DATA) ? await adapter.list(DATA) : { folders: [] };
            if (token !== this.loadEpoch) return;
            const projects = listing.folders.map((path) => path.split("/").pop() ?? "").filter((id) => PROJECT.test(id)).sort();
            this.projectSelect.empty();
            for (const id of projects) this.projectSelect.createEl("option", { text: id.slice(0, -17), value: id });
            if (!projects.length) {
                this.sayStatus("Export a project: trace obsidian --vault <vault> --graph --include-history --install-view", true);
                this.simNodes = [];
                this.simEdges = [];
                this.drawCanvas();
                return;
            }
            if (!projects.includes(this.state.project)) {
                this.state = { ...initial(projects[0]), mode: this.state.mode, preset: this.state.preset };
            }
            this.projectSelect.value = this.state.project;
            const data = await Snapshot.open(adapter, this.state.project);
            if (token !== this.loadEpoch) return;
            this.data = data;
            this.lastRefreshAt = new Date().toLocaleTimeString();
            this.staleOnDisk = false;
            this.cross.checked = this.state.cross;

            if (data.hasExplorer) {
                const [meta, gitIdx] = await Promise.all([data.explorerMeta(), data.explorerGitHistory()]);
                if (token !== this.loadEpoch) return;
                this.expMeta = meta;
                this.gitIndex = gitIdx;
                this.populateMetaControls(meta);
                if (this.state.mode === "explorer") {
                    await this.refreshExplorerGraph();
                } else {
                    await this.renderTree();
                }
                const gitInfo = meta.exportedGitCommits
                    ? ` · ${meta.exportedGitCommits}/${meta.totalReachableCommits ?? meta.exportedGitCommits} commits`
                    : "";
                const warn = Boolean(meta.truncated?.events || meta.truncated?.globalFiles);
                this.sayStatus(
                    `Gen ${data.meta.generation.slice(0, 8)} · ${meta.nodeCount.toLocaleString()} exported nodes · ${meta.edgeCount.toLocaleString()} edges${gitInfo} · ${this.lastRefreshAt}`
                    + (warn ? " · Export bounded" : ""),
                    warn,
                );
            } else {
                this.sayStatus("v1 snapshot detected (Tree View). Re-export with TRACE to enable Explorer v2.", true);
                this.state.mode = "tree";
                this.applyModeVisibility();
                await this.renderTree();
            }
        } catch (error) {
            if (token === this.loadEpoch) {
                this.sayStatus(error instanceof Error ? error.message : "The graph snapshot could not be read.", true);
                this.simNodes = [];
                this.simEdges = [];
                this.drawCanvas();
            }
        }
    }

    private populateMetaControls(meta: ExplorerMeta) {
        for (const [k, el] of this.layerCountEls) {
            el.setText(String(meta.layerCounts[k] ?? 0));
        }
        this.sessionSelect.empty();
        this.sessionSelect.createEl("option", { text: "All sessions", value: "" });
        for (const sid of meta.sessions) {
            this.sessionSelect.createEl("option", { text: sid.slice(0, 32), value: sid });
        }
        this.sessionSelect.value = this.sessionFilter;

        this.statsContainer.empty();
        const boxes: [string, string][] = [
            ["Exported", meta.nodeCount.toLocaleString()],
            ["Edges", meta.edgeCount.toLocaleString()],
            ["Commits", String(meta.exportedGitCommits ?? meta.layerCounts.git ?? 0)],
            ["Unassigned", String(meta.unassignedEventCount + meta.unassignedSessionCount)],
        ];
        for (const [k, v] of boxes) {
            const box = this.statsContainer.createDiv({ cls: "trace-stat-box" });
            box.createSpan({ text: k });
            box.appendText(v);
        }
    }

    private matchesStatusAndTime(node: ExplorerNode): boolean {
        if (this.statusFilters.size > 0) {
            let hit = false;
            if (this.statusFilters.has("current") && node.freshness === "current") hit = true;
            if (this.statusFilters.has("changed") && node.freshness === "changed") hit = true;
            if (this.statusFilters.has("superseded") && node.lifecycle === "superseded") hit = true;
            if (this.statusFilters.has("unresolved") && (node.kind === "unresolved_reference" || node.kind === "deleted_entity" || node.identityStatus === "missing")) hit = true;
            if (this.statusFilters.has("ambiguous") && (node.identityStatus === "ambiguous" || node.lifecycle === "conflicting")) hit = true;
            if (!hit) return false;
        }
        if (this.dateFrom || this.dateTo) {
            const ts = node.eventTime ?? node.recordedTime ?? node.commitTime ?? node.timestamp ?? "";
            if (node.layer !== "structural") {
                if (!ts) return false;
                const d = ts.slice(0, 10);
                if (this.dateFrom && d < this.dateFrom) return false;
                if (this.dateTo && d > this.dateTo) return false;
            }
        }
        if (this.sessionFilter && node.layer === "transcript" && node.sessionId && node.sessionId !== this.sessionFilter) {
            return false;
        }
        return true;
    }

    private showEmptyOverlay(title: string, body: string, actionLabel?: string, action?: () => void) {
        if (!this.emptyOverlayEl) return;
        this.emptyOverlayEl.empty();
        this.emptyOverlayEl.createEl("h4", { text: title });
        this.emptyOverlayEl.createEl("p", { text: body });
        if (actionLabel && action) control(this.emptyOverlayEl, actionLabel, action);
        this.emptyOverlayEl.hidden = false;
    }

    private hideEmptyOverlay() {
        if (this.emptyOverlayEl) this.emptyOverlayEl.hidden = true;
    }

    private async refreshExplorerGraph() {
        const data = this.data;
        if (!data || !data.hasExplorer || !this.expMeta) return;
        const token = ++this.epoch;
        const t0 = performance.now();
        this.hideEmptyOverlay();
        this.loadMoreBtn.hidden = true;
        const maxNodes = this.cfg.performance.maxVisibleNodes;

        try {
            let nodes: ExplorerNode[] = [];
            let edges: ExplorerEdge[] = [];
            let capped = false;
            let hasMoreCommits = false;

            if (this.state.scope === "local" && this.state.focusId) {
                const exp = await data.expandNeighborhood(
                    [this.state.focusId, ...this.expandedNodes],
                    this.state.depth,
                    this.layers,
                    maxNodes,
                );
                nodes = exp.nodes;
                edges = exp.edges;
                capped = exp.truncated;
            } else if (this.state.preset === "architecture") {
                const global = await data.explorerGlobal();
                const anchors = global.nodes.filter((n) => isAnchorKind(n.kind));
                const files = global.nodes
                    .filter((n) => !isAnchorKind(n.kind))
                    .sort((a, b) => (b.degree ?? 0) - (a.degree ?? 0) || (b.counts?.symbols ?? 0) - (a.counts?.symbols ?? 0));
                if (this.cfg.performance.progressiveLoading && global.nodes.length > maxNodes) {
                    capped = true;
                    const chosenAnchors = anchors.slice(0, Math.min(anchors.length, Math.max(20, Math.floor(maxNodes * 0.3))));
                    const chosenFiles = files.slice(0, Math.max(10, maxNodes - chosenAnchors.length));
                    nodes = [...chosenAnchors, ...chosenFiles];
                } else {
                    nodes = [...anchors, ...files];
                }
                const live = new Set(nodes.map((n) => n.id));
                edges = global.edges.filter((e) => live.has(e.source) && live.has(e.target));
                if (this.state.level >= 2 && nodes.length < maxNodes) {
                    const seeds = [...files.slice(0, 20).map((n) => n.id), ...this.expandedNodes];
                    const exp = await data.expandNeighborhood(seeds, 1, this.layers, maxNodes);
                    const merged = new Map(nodes.map((n) => [n.id, n]));
                    for (const en of exp.nodes) {
                        if (merged.size >= maxNodes) { capped = true; break; }
                        merged.set(en.id, en);
                    }
                    nodes = [...merged.values()];
                    const liveAll = new Set(nodes.map((n) => n.id));
                    const eMap = new Map(edges.map((e) => [e.id, e]));
                    for (const ee of exp.edges) {
                        if (liveAll.has(ee.source) && liveAll.has(ee.target)) eMap.set(ee.id, ee);
                    }
                    edges = [...eMap.values()];
                }
            } else if (this.state.preset === "memory") {
                const idx = await data.explorerSearchIndex();
                const memIds = idx
                    .filter((item) => item.layer === "episodic" || item.layer === "transcript")
                    .slice(0, maxNodes)
                    .map((item) => item.id);
                if (memIds.length === 0) {
                    nodes = [];
                    edges = [];
                    this.showEmptyOverlay(
                        "No episodic or transcript memory yet",
                        "This project currently has 0 recorded decisions, investigations, or transcript sessions. Switch to Evolution to explore Git history or Architecture to browse code.",
                        "Open Evolution",
                        () => this.applyPreset("evolution"),
                    );
                } else {
                    const exp = await data.expandNeighborhood(
                        [...memIds, ...this.expandedNodes],
                        1,
                        this.layers,
                        maxNodes,
                    );
                    nodes = exp.nodes;
                    edges = exp.edges;
                    capped = exp.truncated;
                }
            } else if (this.state.preset === "evolution") {
                const gitIdx = this.gitIndex ?? await data.explorerGitHistory();
                const idx = await data.explorerSearchIndex();
                const histIds = idx.filter((i) => i.layer === "historical" || (i.layer === "episodic" && i.lifecycle === "superseded")).map((i) => i.id);
                const commitIds = gitIdx
                    ? gitIdx.commits.slice(0, this.gitCommitLimit).map((c) => c.id)
                    : idx.filter((i) => i.layer === "git").slice(0, this.gitCommitLimit).map((i) => i.id);
                hasMoreCommits = Boolean(gitIdx && gitIdx.commits.length > this.gitCommitLimit);
                if (commitIds.length === 0 && histIds.length === 0) {
                    this.showEmptyOverlay(
                        "No Git history exported",
                        "Re-export with --include-history inside a Git repository to inspect commits, changed files, and renames.",
                        "Open Architecture",
                        () => this.applyPreset("architecture"),
                    );
                } else {
                    const seeds = [...commitIds, ...histIds, ...this.expandedNodes];
                    const exp = await data.expandNeighborhood(seeds, 1, this.layers, maxNodes);
                    nodes = exp.nodes;
                    edges = exp.edges;
                    capped = exp.truncated;
                    // Prefer chronological commit parent links + renames + changed files over noisy structural edges.
                    edges = edges.filter((e) => e.kind !== "CONTAINS" && e.kind !== "CALLS" && e.kind !== "REFERENCES" || e.layer !== "structural");
                }
            } else {
                // Complete preset: balanced mix of repo anchors, top files, episodic, transcript, historical, and recent commits.
                const [global, idx, gitIdx] = await Promise.all([
                    data.explorerGlobal(),
                    data.explorerSearchIndex(),
                    data.explorerGitHistory(),
                ]);
                const picked = new Set<string>();
                const pushCap = (id: string, limit: number) => {
                    if (picked.size < limit) picked.add(id);
                };
                for (const id of this.expandedNodes) pushCap(id, maxNodes);
                for (const it of idx) if (it.layer === "episodic" || it.layer === "transcript" || it.layer === "historical") pushCap(it.id, maxNodes);
                const commitList = gitIdx ? gitIdx.commits.slice(0, Math.min(40, this.gitCommitLimit)).map((c) => c.id) : [];
                hasMoreCommits = Boolean(gitIdx && gitIdx.commits.length > Math.min(40, this.gitCommitLimit));
                for (const cid of commitList) pushCap(cid, maxNodes);
                const anchors = global.nodes.filter((n) => isAnchorKind(n.kind)).slice(0, Math.floor(maxNodes * 0.25));
                for (const a of anchors) pushCap(a.id, maxNodes);
                const topFiles = global.nodes
                    .filter((n) => !isAnchorKind(n.kind))
                    .sort((a, b) => (b.degree ?? 0) - (a.degree ?? 0));
                for (const f of topFiles) pushCap(f.id, maxNodes);
                if (picked.size < global.nodes.length + (this.expMeta.layerCounts.git ?? 0)) capped = true;

                const loaded = await data.getNodesBatch([...picked]);
                const exp = await data.expandNeighborhood([...picked].slice(0, 120), 1, this.layers, maxNodes);
                const nMap = new Map<string, ExplorerNode>();
                for (const n of loaded) if (this.layers.has(n.layer)) nMap.set(n.id, n);
                for (const n of exp.nodes) if (nMap.size < maxNodes && this.layers.has(n.layer)) nMap.set(n.id, n);
                nodes = [...nMap.values()];
                const live = new Set(nodes.map((n) => n.id));
                const eMap = new Map<string, ExplorerEdge>();
                for (const ge of global.edges) if (live.has(ge.source) && live.has(ge.target)) eMap.set(ge.id, ge);
                for (const ee of exp.edges) if (live.has(ee.source) && live.has(ee.target)) eMap.set(ee.id, ee);
                edges = [...eMap.values()];
            }

            if (token !== this.epoch) return;
            nodes = nodes.filter((n) => this.layers.has(n.layer) && this.matchesStatusAndTime(n));
            const liveRawIds = new Set(nodes.map((n) => n.id));
            edges = edges.filter((e) => liveRawIds.has(e.source) && liveRawIds.has(e.target));
            this.lastRawNodes = nodes;
            this.lastRawEdges = edges;

            this.loadMoreBtn.hidden = !hasMoreCommits;
            if (hasMoreCommits && this.gitIndex) {
                const rem = this.gitIndex.commits.length - (this.state.preset === "complete" ? Math.min(40, this.gitCommitLimit) : this.gitCommitLimit);
                this.loadMoreBtn.setText(`+ Load commits (${rem} more)`);
            }

            const dt = Math.round((performance.now() - t0) * 10) / 10;
            this.applyClusterProjection(capped, dt);
        } catch (error) {
            if (token === this.epoch) this.sayStatus(error instanceof Error ? error.message : "Failed to render graph.", true);
        }
    }

    private renderClustersPanel(rawNodes: ExplorerNode[]) {
        const host = this.clustersContainer;
        if (!host) return;
        host.empty();
        const counts = new Map<string, number>();
        for (const n of rawNodes) {
            if (n.kind === "repository") continue;
            const ck = clusterOf(n);
            counts.set(ck, (counts.get(ck) ?? 0) + 1);
        }
        const sorted = [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).slice(0, 14);
        if (!sorted.length) {
            host.createDiv({ cls: "trace-inspector-sub", text: "No clusters visible." });
            return;
        }
        for (const [ck, count] of sorted) {
            const row = host.createDiv({ cls: "trace-cluster-row" });
            const lbl = row.createSpan({ cls: "trace-cluster-name", text: clusterLabel(ck) });
            lbl.title = `${clusterLabel(ck)} (${count} nodes)`;
            row.createSpan({ cls: "trace-count-pill", text: String(count) });
            const collapsed = this.collapsedClusters.has(ck);
            control(row, collapsed ? "▸" : "▾", () => {
                if (collapsed) this.collapsedClusters.delete(ck);
                else this.collapsedClusters.add(ck);
                this.applyClusterProjection();
            }, { title: collapsed ? `Expand ${clusterLabel(ck)}` : `Collapse ${clusterLabel(ck)}` });
            const iso = this.isolatedCluster === ck;
            const isoBtn = control(row, iso ? "All" : "Only", () => {
                this.isolatedCluster = iso ? null : ck;
                this.applyClusterProjection();
            }, { title: iso ? "Exit cluster isolation" : `Isolate ${clusterLabel(ck)}` });
            if (iso) isoBtn.addClass("is-active");
        }
    }

    private applyClusterProjection(capped = false, filterMs?: number) {
        if (!this.expMeta) return;
        const t0 = performance.now();
        let sourceNodes = this.lastRawNodes;
        let sourceEdges = this.lastRawEdges;
        this.renderClustersPanel(sourceNodes);

        if (this.isolatedCluster) {
            const iso = this.isolatedCluster;
            const isoIds = new Set(sourceNodes.filter((n) => clusterOf(n) === iso || n.kind === "repository").map((n) => n.id));
            sourceNodes = sourceNodes.filter((n) => isoIds.has(n.id));
            sourceEdges = sourceEdges.filter((e) => isoIds.has(e.source) && isoIds.has(e.target));
        }
        this.exitIsoBtn.hidden = !this.isolatedCluster;

        // Fold visually collapsed clusters into single summary proxy nodes (zero canonical mutation).
        const collapsedGroups = new Map<string, ExplorerNode[]>();
        const visibleNodes: ExplorerNode[] = [];
        const nodeRedirect = new Map<string, string>();
        for (const n of sourceNodes) {
            const ck = clusterOf(n);
            if (n.kind !== "repository" && this.collapsedClusters.has(ck)) {
                const list = collapsedGroups.get(ck) ?? [];
                list.push(n);
                collapsedGroups.set(ck, list);
                nodeRedirect.set(n.id, `cluster:${ck}`);
            } else {
                visibleNodes.push(n);
                nodeRedirect.set(n.id, n.id);
            }
        }
        for (const [ck, members] of collapsedGroups) {
            const rep = members[0];
            visibleNodes.push({
                id: `cluster:${ck}`,
                layer: rep.layer,
                kind: rep.layer === "structural" ? "directory" : rep.kind,
                originalId: ck,
                label: `${clusterLabel(ck)} (${members.length})`,
                dirGroup: ck,
                degree: members.length,
                provenance: "visual-cluster",
                freshness: "unknown",
                identityStatus: "resolved",
                lifecycle: "unknown",
                verification: "observed",
                availability: "available",
                openable: false,
                projectId: rep.projectId,
                notes: [`Visually collapsed cluster containing ${members.length} recorded nodes. Click Expand cluster to restore.`],
            });
        }
        const liveIds = new Set(visibleNodes.map((n) => n.id));
        const seenEdges = new Set<string>();
        const visibleEdges: ExplorerEdge[] = [];
        for (const e of sourceEdges) {
            const s = nodeRedirect.get(e.source);
            const t = nodeRedirect.get(e.target);
            if (!s || !t || s === t || !liveIds.has(s) || !liveIds.has(t)) continue;
            const key = `${s}|${t}|${e.kind}`;
            if (seenEdges.has(key)) continue;
            seenEdges.add(key);
            visibleEdges.push(s === e.source && t === e.target ? e : { ...e, id: key, source: s, target: t });
        }

        if (this.selectedId && !liveIds.has(this.selectedId)) {
            this.selectedId = null;
            if (!this.state.inspectorPinned) {
                this.state.rightOpen = false;
                this.explorerShell.addClass("is-right-collapsed");
            }
        }
        this.buildSimulation(visibleNodes, visibleEdges);
        this.updateContextualLegend();
        const dt = filterMs ?? Math.round((performance.now() - t0) * 10) / 10;
        const isoLabel = this.isolatedCluster ? ` · Isolated: ${clusterLabel(this.isolatedCluster)}` : "";
        this.centerBarStats.setText(
            `Rendered ${visibleNodes.length.toLocaleString()} / ${this.expMeta.nodeCount.toLocaleString()} nodes · ${visibleEdges.length.toLocaleString()} edges`
            + (capped ? " (bounded)" : "") + isoLabel + (this.staleOnDisk ? " · stale" : ""),
        );
        this.recordMetrics({ lastFilterMs: dt });
        if (this.selectedId && liveIds.has(this.selectedId)) {
            const selNode = this.simNodeMap.get(this.selectedId)?.data;
            if (selNode) void this.renderExplorerInspector(selNode);
        }
    }

    private radiusFor(node: ExplorerNode, degree: number): number {
        const s = this.cfg.display.nodeSize;
        if (node.layer === "structural") {
            if (node.kind === "repository") return 11 * s;
            if (node.kind === "directory" || node.kind === "package") return 7.2 * s;
            if (node.kind === "file" || node.kind === "module") {
                const bonus = this.cfg.display.sizeByConnectivity ? Math.min(4.6, Math.log2(1 + degree) * 1.15) : 0;
                return (3.8 + bonus) * s;
            }
            return 3.2 * s;
        }
        if (node.layer === "episodic") return (node.verification === "verified" ? 7.8 : 6.8) * s;
        if (node.layer === "git") return (6.0 + (this.cfg.display.sizeByConnectivity ? Math.min(3.5, Math.log2(1 + degree) * 0.9) : 0)) * s;
        if (node.layer === "transcript") return (node.kind === "session" ? 7 : 5.2) * s;
        return 6.2 * s;
    }

    private updateRadii() {
        for (const sn of this.simNodes) {
            sn.radius = this.radiusFor(sn.data, sn.degree);
        }
    }

    private buildSimulation(nodes: ExplorerNode[], edges: ExplorerEdge[]) {
        this.cancelSim();
        const prev = new Map(this.simNodes.map((sn) => [sn.data.id, sn]));
        const deg = new Map<string, number>();
        for (const e of edges) {
            deg.set(e.source, (deg.get(e.source) ?? 0) + 1);
            deg.set(e.target, (deg.get(e.target) ?? 0) + 1);
        }

        // Phyllotaxis directory-cluster seeding so clusters start separated cleanly.
        const clusters = [...new Set(nodes.map((n) => clusterOf(n)))].sort();
        const clusterCenters = new Map<string, [number, number]>();
        const clusterSpacing = Math.max(180, Math.sqrt(Math.max(1, clusters.length)) * 125 * Math.max(0.6, this.cfg.forces.clusterSeparation + 0.5));
        clusters.forEach((ck, i) => {
            if (ck === ".") {
                clusterCenters.set(ck, [0, 0]);
            } else {
                const ang = i * 2.399963229728653; // Golden angle
                const r = clusterSpacing * Math.sqrt((i + 1) / Math.max(1, clusters.length));
                clusterCenters.set(ck, [Math.cos(ang) * r, Math.sin(ang) * r]);
            }
        });

        this.simNodes = nodes.map((n, idx) => {
            const d = deg.get(n.id) ?? n.degree ?? 0;
            const ck = clusterOf(n);
            const old = prev.get(n.id);
            if (old) {
                return { ...old, data: n, degree: d, clusterKey: ck, radius: this.radiusFor(n, d) };
            }
            const [cx, cy] = clusterCenters.get(ck) ?? [0, 0];
            if (n.kind === "repository") {
                return { data: n, x: 0, y: 0, vx: 0, vy: 0, radius: this.radiusFor(n, d), degree: d, clusterKey: ck, pinned: false };
            }
            if (n.layer === "git" && typeof n.commitOrder === "number") {
                // Arrange Git commits smoothly along a subtle chronological arc!
                const t = n.commitOrder / Math.max(1, nodes.length);
                const x = -280 + (n.commitOrder % 12) * 52;
                const y = -180 + Math.floor(n.commitOrder / 12) * 58 + Math.sin(t * Math.PI * 4) * 18;
                return { data: n, x, y, vx: 0, vy: 0, radius: this.radiusFor(n, d), degree: d, clusterKey: ck, pinned: false };
            }
            const angle = hashSeed(n.id) * Math.PI * 2 + idx * 0.27;
            const dist = isAnchorKind(n.kind) ? 14 : (22 + 64 * Math.sqrt(hashSeed(n.id + ":r")));
            return {
                data: n,
                x: cx + Math.cos(angle) * dist,
                y: cy + Math.sin(angle) * dist,
                vx: 0,
                vy: 0,
                radius: this.radiusFor(n, d),
                degree: d,
                clusterKey: ck,
                pinned: false,
            };
        });

        this.simNodeMap = new Map(this.simNodes.map((sn) => [sn.data.id, sn]));
        this.simEdges = edges;
        this.neighborMap.clear();
        for (const e of edges) {
            if (!this.neighborMap.has(e.source)) this.neighborMap.set(e.source, new Set());
            if (!this.neighborMap.has(e.target)) this.neighborMap.set(e.target, new Set());
            this.neighborMap.get(e.source)!.add(e.target);
            this.neighborMap.get(e.target)!.add(e.source);
        }

        // Fast warm-start so first visible frame is immediately well-clustered and collision-free.
        this.simTicks = 0;
        this.simAlpha = 1.0;
        const warm = this.cfg.performance.reducedMotion ? 36 : (nodes.length <= 160 ? 85 : (nodes.length <= 420 ? 50 : 28));
        for (let i = 0; i < warm; i++) this.stepPhysics();
        this.fitToView(false);
        if (!this.cfg.performance.reducedMotion) {
            this.startSimLoop(120);
        }
    }

    private reheatAndDraw(ticks: number) {
        this.simAlpha = 0.85;
        if (this.cfg.performance.reducedMotion) {
            for (let i = 0; i < 18; i++) this.stepPhysics();
            this.drawCanvas();
            return;
        }
        this.simTicks = 0;
        this.startSimLoop(ticks);
    }

    private reseedLayout() {
        const clusters = [...new Set(this.simNodes.map((sn) => sn.clusterKey))].sort();
        const centers = new Map<string, [number, number]>();
        const spread = Math.max(180, Math.sqrt(Math.max(1, clusters.length)) * 125 * Math.max(0.6, this.cfg.forces.clusterSeparation + 0.5));
        clusters.forEach((ck, i) => {
            const ang = i * 2.399963229728653;
            const r = ck === "." ? 0 : spread * Math.sqrt((i + 1) / Math.max(1, clusters.length));
            centers.set(ck, [Math.cos(ang) * r, Math.sin(ang) * r]);
        });
        for (let i = 0; i < this.simNodes.length; i++) {
            const sn = this.simNodes[i];
            const [cx, cy] = centers.get(sn.clusterKey) ?? [0, 0];
            const ang = hashSeed(sn.data.id) * Math.PI * 2;
            const r = sn.data.kind === "repository" ? 0 : (isAnchorKind(sn.data.kind) ? 16 : 24 + 62 * Math.sqrt(hashSeed(sn.data.id + ":r")));
            sn.x = cx + Math.cos(ang) * r;
            sn.y = cy + Math.sin(ang) * r;
            sn.vx = 0;
            sn.vy = 0;
            sn.pinned = false;
        }
        for (let i = 0; i < 36; i++) this.stepPhysics();
        this.fitToView();
        if (!this.cfg.performance.reducedMotion) this.startSimLoop(150);
    }

    private cancelSim() {
        if (this.simFrame !== undefined) {
            window.cancelAnimationFrame(this.simFrame);
            this.simFrame = undefined;
        }
    }

    private startSimLoop(maxTicks: number) {
        this.cancelSim();
        this.lastFrameTs = performance.now();
        const step = (ts: number) => {
            if (!this.canvasHost || this.state.mode !== "explorer") return;
            const dt = ts - this.lastFrameTs;
            this.lastFrameTs = ts;
            if (dt > 1 && dt < 250) {
                const instFps = 1000 / dt;
                this.fpsEMA = this.fpsEMA ? this.fpsEMA * 0.85 + instFps * 0.15 : instFps;
            }
            this.stepPhysics();
            this.drawCanvas();
            this.simTicks++;
            if (this.simTicks < maxTicks) {
                this.simFrame = window.requestAnimationFrame(step);
            } else {
                this.simFrame = undefined;
                this.recordMetrics();
            }
        };
        this.simFrame = window.requestAnimationFrame(step);
    }

    private stepPhysics() {
        const list = this.simNodes;
        const n = list.length;
        if (n === 0) return;
        const f = this.cfg.forces;
        const alpha = this.simAlpha;
        const repulse = f.repulsion;
        const springLen = f.linkDistance;
        const springK = f.linkStrength;
        const gravity = f.centerForce;
        const colPad = Math.max(this.cfg.display.nodeSpacing, f.collisionRadius);
        const clusterSep = f.clusterSeparation;
        const damping = 0.78;

        // 1. Cluster centroids for O(K^2) macro-repulsion & cohesion (zero fabricated edges).
        const cSumX = new Map<string, number>();
        const cSumY = new Map<string, number>();
        const cCount = new Map<string, number>();
        for (let i = 0; i < n; i++) {
            const sn = list[i];
            cSumX.set(sn.clusterKey, (cSumX.get(sn.clusterKey) ?? 0) + sn.x);
            cSumY.set(sn.clusterKey, (cSumY.get(sn.clusterKey) ?? 0) + sn.y);
            cCount.set(sn.clusterKey, (cCount.get(sn.clusterKey) ?? 0) + 1);
        }
        const cKeys = [...cCount.keys()];
        const cPushX = new Map<string, number>();
        const cPushY = new Map<string, number>();
        if (clusterSep > 0 && cKeys.length > 1) {
            for (let i = 0; i < cKeys.length; i++) {
                const ka = cKeys[i];
                const ax = (cSumX.get(ka) ?? 0) / (cCount.get(ka) ?? 1);
                const ay = (cSumY.get(ka) ?? 0) / (cCount.get(ka) ?? 1);
                for (let j = i + 1; j < cKeys.length; j++) {
                    const kb = cKeys[j];
                    const bx = (cSumX.get(kb) ?? 0) / (cCount.get(kb) ?? 1);
                    const by = (cSumY.get(kb) ?? 0) / (cCount.get(kb) ?? 1);
                    let dx = ax - bx;
                    let dy = ay - by;
                    const d2 = dx * dx + dy * dy;
                    if (d2 > 360_000) continue;
                    const d = Math.max(8, Math.sqrt(d2));
                    const force = (18 * clusterSep) / d;
                    const fx = (dx / d) * force;
                    const fy = (dy / d) * force;
                    cPushX.set(ka, (cPushX.get(ka) ?? 0) + fx);
                    cPushY.set(ka, (cPushY.get(ka) ?? 0) + fy);
                    cPushX.set(kb, (cPushX.get(kb) ?? 0) - fx);
                    cPushY.set(kb, (cPushY.get(kb) ?? 0) - fy);
                }
            }
        }

        // 2. Build uniform SpatialGrid for O(N) short-range repulsion & collision avoidance.
        const repulseRange = 220;
        const grid = new SpatialGrid(Math.max(48, colPad * 2 + 28));
        for (let i = 0; i < n; i++) grid.insert(i, list[i].x, list[i].y);

        for (let i = 0; i < n; i++) {
            const a = list[i];
            if (a.pinned) continue;
            const gPull = a.data.kind === "repository" ? gravity * 3.0 : gravity;
            a.vx -= a.x * gPull * alpha;
            a.vy -= a.y * gPull * alpha;

            if (clusterSep > 0) {
                const cnt = cCount.get(a.clusterKey) ?? 1;
                if (cnt > 1) {
                    const mx = (cSumX.get(a.clusterKey) ?? 0) / cnt;
                    const my = (cSumY.get(a.clusterKey) ?? 0) / cnt;
                    a.vx += (mx - a.x) * 0.015 * clusterSep * alpha;
                    a.vy += (my - a.y) * 0.015 * clusterSep * alpha;
                }
                a.vx += (cPushX.get(a.clusterKey) ?? 0) * 0.14 * alpha;
                a.vy += (cPushY.get(a.clusterKey) ?? 0) * 0.14 * alpha;
            }

            grid.queryNeighbors(a.x, a.y, repulseRange, (j) => {
                if (j <= i) return;
                const b = list[j];
                let dx = a.x - b.x;
                let dy = a.y - b.y;
                let d2 = dx * dx + dy * dy;
                if (d2 < 0.5) { dx = 0.7; dy = 0.3; d2 = 0.58; }
                if (d2 > repulseRange * repulseRange) return;
                const diffCluster = a.clusterKey !== b.clusterKey ? (1 + clusterSep * 0.65) : 1;
                const force = ((repulse * diffCluster) / d2) * alpha;
                const inv = 1 / Math.sqrt(d2);
                const fx = dx * inv * force;
                const fy = dy * inv * force;
                a.vx += fx;
                a.vy += fy;
                if (!b.pinned) { b.vx -= fx; b.vy -= fy; }
            });
        }

        // 3. Edge springs
        for (let i = 0; i < this.simEdges.length; i++) {
            const e = this.simEdges[i];
            const a = this.simNodeMap.get(e.source);
            const b = this.simNodeMap.get(e.target);
            if (!a || !b || a === b) continue;
            const dx = b.x - a.x;
            const dy = b.y - a.y;
            const d = Math.max(1, Math.sqrt(dx * dx + dy * dy));
            const targetLen = e.kind === "CONTAINS" ? springLen * 0.65
                : e.kind === "PARENT_OF" ? springLen * 0.55
                : springLen;
            const force = (d - targetLen) * springK * alpha;
            const fx = (dx / d) * force;
            const fy = (dy / d) * force;
            if (!a.pinned) { a.vx += fx; a.vy += fy; }
            if (!b.pinned) { b.vx -= fx; b.vy -= fy; }
        }

        // 4. Velocity integration
        for (let i = 0; i < n; i++) {
            const sn = list[i];
            if (sn.pinned) { sn.vx = 0; sn.vy = 0; continue; }
            sn.vx *= damping;
            sn.vy *= damping;
            const cap = 24;
            if (sn.vx > cap) sn.vx = cap;
            if (sn.vx < -cap) sn.vx = -cap;
            if (sn.vy > cap) sn.vy = cap;
            if (sn.vy < -cap) sn.vy = -cap;
            sn.x += sn.vx;
            sn.y += sn.vy;
        }

        // 5. O(N) SpatialGrid hard circle-circle collision avoidance (2 relaxation passes).
        if (f.collisionAvoidance) {
            for (let pass = 0; pass < 2; pass++) {
                const cGrid = new SpatialGrid(Math.max(40, colPad * 2 + 24));
                for (let i = 0; i < n; i++) cGrid.insert(i, list[i].x, list[i].y);
                for (let i = 0; i < n; i++) {
                    const a = list[i];
                    const queryR = a.radius + colPad + 22;
                    cGrid.queryNeighbors(a.x, a.y, queryR, (j) => {
                        if (j <= i) return;
                        const b = list[j];
                        const minDist = a.radius + b.radius + colPad;
                        const dx = b.x - a.x;
                        const dy = b.y - a.y;
                        const d2 = dx * dx + dy * dy;
                        if (d2 >= minDist * minDist) return;
                        const d = Math.max(0.05, Math.sqrt(d2));
                        const overlap = (minDist - d) * 0.52;
                        const nx = d2 < 0.01 ? 1 : dx / d;
                        const ny = d2 < 0.01 ? 0 : dy / d;
                        if (!a.pinned) { a.x -= nx * overlap; a.y -= ny * overlap; }
                        if (!b.pinned) { b.x += nx * overlap; b.y += ny * overlap; }
                    });
                }
            }
        }
        // Gentle velocity annealing for stable resting layout.
        this.simAlpha = Math.max(0.08, this.simAlpha * 0.985);
    }

    private fitToView(animate = true) {
        if (this.camAnimFrame !== undefined) { window.cancelAnimationFrame(this.camAnimFrame); this.camAnimFrame = undefined; }
        if (!this.canvasHost || this.simNodes.length === 0) {
            this.camX = 0; this.camY = 0; this.camScale = 1;
            this.zoomPctLabel?.setText("100%");
            this.drawCanvas();
            return;
        }
        const rect = this.canvasHost.getBoundingClientRect();
        const w = Math.max(120, rect.width);
        const h = Math.max(120, rect.height);
        const xs = this.simNodes.map((sn) => sn.x).sort((a, b) => a - b);
        const ys = this.simNodes.map((sn) => sn.y).sort((a, b) => a - b);
        const trim = this.simNodes.length >= 30 ? Math.floor(this.simNodes.length * 0.03) : 0;
        const minX = xs[trim] - 32;
        const maxX = xs[xs.length - 1 - trim] + 32;
        const minY = ys[trim] - 32;
        const maxY = ys[ys.length - 1 - trim] + 32;
        const gw = Math.max(100, maxX - minX);
        const gh = Math.max(100, maxY - minY);
        const targetScale = Math.max(0.4, Math.min(1.65, Math.min((w * 0.88) / gw, (h * 0.86) / gh)));
        const targetX = w / 2 - ((minX + maxX) / 2) * targetScale;
        const targetY = h / 2 - ((minY + maxY) / 2) * targetScale;

        if (!animate || this.cfg.performance.reducedMotion) {
            this.camScale = targetScale;
            this.camX = targetX;
            this.camY = targetY;
            this.zoomPctLabel?.setText(`${Math.round(this.camScale * 100)}%`);
            this.drawCanvas();
            return;
        }
        const sx = this.camX, sy = this.camY, ss = this.camScale;
        const start = performance.now();
        const dur = 220;
        const tick = (now: number) => {
            const p = Math.min(1, (now - start) / dur);
            const ease = 1 - Math.pow(1 - p, 3);
            this.camX = sx + (targetX - sx) * ease;
            this.camY = sy + (targetY - sy) * ease;
            this.camScale = ss + (targetScale - ss) * ease;
            this.zoomPctLabel?.setText(`${Math.round(this.camScale * 100)}%`);
            this.drawCanvas();
            if (p < 1) this.camAnimFrame = window.requestAnimationFrame(tick);
            else this.camAnimFrame = undefined;
        };
        this.camAnimFrame = window.requestAnimationFrame(tick);
    }

    private zoomCamera(factor: number) {
        if (!this.canvasHost) return;
        const rect = this.canvasHost.getBoundingClientRect();
        const cx = rect.width / 2;
        const cy = rect.height / 2;
        const next = Math.max(0.25, Math.min(3.5, this.camScale * factor));
        const ratio = next / this.camScale;
        this.camX = cx - (cx - this.camX) * ratio;
        this.camY = cy - (cy - this.camY) * ratio;
        this.camScale = next;
        this.zoomPctLabel?.setText(`${Math.round(this.camScale * 100)}%`);
        this.drawCanvas();
    }

    private scheduleResize() {
        window.requestAnimationFrame(() => this.drawCanvas());
    }

    private screenToWorld(clientX: number, clientY: number): [number, number] {
        const rect = this.canvasHost!.getBoundingClientRect();
        return [(clientX - rect.left - this.camX) / this.camScale, (clientY - rect.top - this.camY) / this.camScale];
    }

    private hitTest(wx: number, wy: number): SimNode | null {
        for (let i = this.simNodes.length - 1; i >= 0; i--) {
            const sn = this.simNodes[i];
            const dx = wx - sn.x;
            const dy = wy - sn.y;
            const r = sn.radius + 5;
            if (dx * dx + dy * dy <= r * r) return sn;
        }
        return null;
    }

    private installCanvasInteractions() {
        const host = this.canvasHost!;
        this.resizeObserver = new ResizeObserver(() => this.drawCanvas());
        this.resizeObserver.observe(host);

        let panning = false;
        let lastX = 0, lastY = 0;
        let moved = false;

        host.addEventListener("pointerdown", (event) => {
            if (event.button !== 0) return;
            host.focus({ preventScroll: true });
            const [wx, wy] = this.screenToWorld(event.clientX, event.clientY);
            const hit = this.hitTest(wx, wy);
            lastX = event.clientX;
            lastY = event.clientY;
            moved = false;
            if (hit) {
                this.draggedNode = hit;
                hit.pinned = true;
            } else {
                panning = true;
                host.addClass("is-panning");
            }
            host.setPointerCapture(event.pointerId);
        });

        host.addEventListener("pointermove", (event) => {
            const dx = event.clientX - lastX;
            const dy = event.clientY - lastY;
            if (Math.abs(dx) > 1 || Math.abs(dy) > 1) moved = true;
            lastX = event.clientX;
            lastY = event.clientY;
            const [wx, wy] = this.screenToWorld(event.clientX, event.clientY);
            if (this.draggedNode) {
                this.draggedNode.x = wx;
                this.draggedNode.y = wy;
                this.drawCanvas();
                return;
            }
            if (panning) {
                this.camX += dx;
                this.camY += dy;
                this.drawCanvas();
                return;
            }
            const hit = this.hitTest(wx, wy);
            const nextHover = hit ? hit.data.id : null;
            if (nextHover !== this.hoveredId) {
                this.hoveredId = nextHover;
                this.drawCanvas();
            }
            if (hit && this.tooltipEl) {
                const rect = host.getBoundingClientRect();
                const extra = hit.data.kind === "git_commit" && hit.data.shortSha ? ` · ${hit.data.shortSha}` : "";
                this.tooltipEl.setText(`${hit.data.label} (${hit.data.kind}${extra})`);
                this.tooltipEl.style.left = `${Math.min(rect.width - 220, event.clientX - rect.left + 12)}px`;
                this.tooltipEl.style.top = `${Math.max(8, event.clientY - rect.top - 28)}px`;
                this.tooltipEl.hidden = false;
            } else if (this.tooltipEl) {
                this.tooltipEl.hidden = true;
            }
        });

        host.addEventListener("pointerup", (event) => {
            if (this.draggedNode) {
                const node = this.draggedNode.data;
                this.draggedNode = null;
                if (!moved) this.selectExplorerNode(node);
            } else if (panning) {
                panning = false;
                host.removeClass("is-panning");
                if (!moved) {
                    this.selectedId = null;
                    if (!this.state.inspectorPinned) {
                        this.state.rightOpen = false;
                        this.applyPanelClasses();
                    }
                    this.drawCanvas();
                }
            }
            if (host.hasPointerCapture(event.pointerId)) host.releasePointerCapture(event.pointerId);
        });

        host.addEventListener("dblclick", (event) => {
            const [wx, wy] = this.screenToWorld(event.clientX, event.clientY);
            const hit = this.hitTest(wx, wy);
            if (!hit) return;
            this.selectedId = hit.data.id;
            this.state.scope = "local";
            this.state.focusId = hit.data.id;
            this.expandedNodes.add(hit.data.id);
            this.state.rightOpen = true;
            this.updateScopeButtons();
            this.applyPanelClasses();
            void this.refreshExplorerGraph();
            void this.renderExplorerInspector(hit.data);
        });

        host.addEventListener("wheel", (event) => {
            event.preventDefault();
            const rect = host.getBoundingClientRect();
            const mx = event.clientX - rect.left;
            const my = event.clientY - rect.top;
            const factor = event.deltaY < 0 ? 1.12 : 0.89;
            const next = Math.max(0.25, Math.min(3.5, this.camScale * factor));
            const ratio = next / this.camScale;
            this.camX = mx - (mx - this.camX) * ratio;
            this.camY = my - (my - this.camY) * ratio;
            this.camScale = next;
            this.zoomPctLabel?.setText(`${Math.round(this.camScale * 100)}%`);
            this.drawCanvas();
        }, { passive: false });
    }

    private drawCanvas() {
        const host = this.canvasHost;
        const canvas = this.canvasEl;
        if (!host || !canvas) return;
        const t0 = performance.now();
        const rect = host.getBoundingClientRect();
        const width = Math.max(1, Math.floor(rect.width));
        const height = Math.max(1, Math.floor(rect.height));
        const dpr = Math.min(2, window.devicePixelRatio || 1);
        if (canvas.width !== width * dpr || canvas.height !== height * dpr) {
            canvas.width = width * dpr;
            canvas.height = height * dpr;
        }
        const ctx = canvas.getContext("2d");
        if (!ctx) return;

        const dCfg = this.cfg.display;
        const { bg, bgIsLight, colors } = this.resolvePalette();
        const cs = getComputedStyle(this.contentEl);
        const edgeCol = cs.getPropertyValue("--trace-edge").trim() || (bgIsLight ? "#cbd5e1" : "#334155");
        const edgeStrong = cs.getPropertyValue("--trace-edge-strong").trim() || (bgIsLight ? "#475569" : "#94a3b8");
        const textCol = bgIsLight ? "#0F172A" : "#F1F5F9";
        const mutedCol = bgIsLight ? "#475569" : "#94A3B8";
        const accentCol = colors.verified_evidence;

        ctx.save();
        ctx.scale(dpr, dpr);
        ctx.fillStyle = bg;
        ctx.fillRect(0, 0, width, height);

        ctx.translate(this.camX, this.camY);
        ctx.scale(this.camScale, this.camScale);

        const activeId = dCfg.highlightNeighbors ? (this.hoveredId ?? this.selectedId) : null;
        const activeNeighbors = activeId ? (this.neighborMap.get(activeId) ?? new Set<string>()) : null;
        const baseEdgeAlpha = dCfg.edgeOpacity;
        const baseEdgeW = dCfg.edgeThickness;

        // Draw edges
        for (const e of this.simEdges) {
            if (!this.relGroups.has(relGroupOf(e.kind))) continue;
            const a = this.simNodeMap.get(e.source);
            const b = this.simNodeMap.get(e.target);
            if (!a || !b) continue;
            const lit = !activeId || e.source === activeId || e.target === activeId;
            ctx.beginPath();
            ctx.moveTo(a.x, a.y);
            ctx.lineTo(b.x, b.y);
            ctx.lineWidth = (lit && activeId ? baseEdgeW * 1.55 : baseEdgeW * 0.85) / this.camScale;
            if (e.kind === "SUPERSEDES") {
                ctx.setLineDash([4 / this.camScale, 3 / this.camScale]);
                ctx.strokeStyle = lit ? colors.superseded : edgeCol;
            } else if (e.kind === "RELOCATED_TO" || e.resolutionStatus === "ambiguous") {
                ctx.setLineDash([3 / this.camScale, 3 / this.camScale]);
                ctx.strokeStyle = lit ? colors.decision : edgeCol;
            } else if (e.kind === "CONFLICTS_WITH") {
                ctx.setLineDash([2 / this.camScale, 2 / this.camScale]);
                ctx.strokeStyle = lit ? colors.finding : edgeCol;
            } else if (e.kind === "PARENT_OF") {
                ctx.setLineDash([]);
                ctx.strokeStyle = lit ? colors.git_commit : edgeCol;
            } else {
                ctx.setLineDash([]);
                ctx.strokeStyle = lit && activeId ? edgeStrong : edgeCol;
            }
            ctx.globalAlpha = activeId ? (lit ? Math.min(1, baseEdgeAlpha + 0.45) : baseEdgeAlpha * 0.14) : baseEdgeAlpha;
            ctx.stroke();
        }
        ctx.setLineDash([]);
        ctx.globalAlpha = 1;

        // Draw nodes using the 11-type colour registry & distinct shapes.
        // Status rings (verified_evidence / superseded / conflicting) are drawn OUTER so type fill stays intact!
        for (const sn of this.simNodes) {
            const n = sn.data;
            const tKey = nodeTypeKey(n);
            const fillCol = colors[tKey];
            const isSel = n.id === this.selectedId;
            const isHov = n.id === this.hoveredId;
            const lit = !activeId || n.id === activeId || (activeNeighbors?.has(n.id) ?? false);
            ctx.globalAlpha = activeId ? (lit ? 1 : 0.15) : 1;

            const r = sn.radius;
            const isCollapsed = n.id.startsWith("cluster:");
            if (isCollapsed) {
                ctx.beginPath();
                ctx.arc(sn.x, sn.y, r + 2, 0, Math.PI * 2);
                ctx.fillStyle = bg;
                ctx.fill();
                ctx.setLineDash([4 / this.camScale, 2 / this.camScale]);
                ctx.strokeStyle = fillCol;
                ctx.lineWidth = 2.0 / this.camScale;
                ctx.stroke();
                ctx.setLineDash([]);
                ctx.beginPath();
                ctx.arc(sn.x, sn.y, Math.max(3, r * 0.45), 0, Math.PI * 2);
                ctx.fillStyle = fillCol;
                ctx.fill();
            } else if (tKey === "repository") {
                ctx.beginPath();
                ctx.rect(sn.x - r * 0.85, sn.y - r * 0.85, r * 1.7, r * 1.7);
                ctx.fillStyle = fillCol;
                ctx.fill();
                ctx.strokeStyle = bgIsLight ? "#334155" : "#475569";
                ctx.lineWidth = 1.8 / this.camScale;
                ctx.stroke();
            } else if (tKey === "directory") {
                ctx.beginPath();
                ctx.arc(sn.x, sn.y, r, 0, Math.PI * 2);
                ctx.fillStyle = bg;
                ctx.fill();
                ctx.strokeStyle = fillCol;
                ctx.lineWidth = 1.8 / this.camScale;
                ctx.stroke();
                ctx.beginPath();
                ctx.arc(sn.x, sn.y, Math.max(2, r * 0.3), 0, Math.PI * 2);
                ctx.fillStyle = fillCol;
                ctx.fill();
            } else if (tKey === "file" || tKey === "symbol") {
                ctx.beginPath();
                ctx.arc(sn.x, sn.y, r, 0, Math.PI * 2);
                ctx.fillStyle = fillCol;
                ctx.fill();
            } else if (tKey === "decision") {
                ctx.beginPath();
                ctx.moveTo(sn.x, sn.y - r * 1.18);
                ctx.lineTo(sn.x + r * 1.18, sn.y);
                ctx.lineTo(sn.x, sn.y + r * 1.18);
                ctx.lineTo(sn.x - r * 1.18, sn.y);
                ctx.closePath();
                ctx.fillStyle = fillCol;
                ctx.fill();
            } else if (tKey === "finding") {
                ctx.beginPath();
                for (let k = 0; k < 5; k++) {
                    const ang = -Math.PI / 2 + (Math.PI * 2 * k) / 5;
                    const px = sn.x + Math.cos(ang) * r * 1.12;
                    const py = sn.y + Math.sin(ang) * r * 1.12;
                    if (k === 0) ctx.moveTo(px, py);
                    else ctx.lineTo(px, py);
                }
                ctx.closePath();
                ctx.fillStyle = fillCol;
                ctx.fill();
            } else if (tKey === "transcript") {
                ctx.beginPath();
                ctx.arc(sn.x, sn.y, r, 0, Math.PI * 2);
                ctx.fillStyle = fillCol;
                ctx.fill();
                ctx.beginPath();
                ctx.arc(sn.x, sn.y, Math.max(1.8, r * 0.42), 0, Math.PI * 2);
                ctx.strokeStyle = bg;
                ctx.lineWidth = 1.4 / this.camScale;
                ctx.stroke();
            } else if (tKey === "git_commit") {
                ctx.beginPath();
                for (let k = 0; k < 6; k++) {
                    const ang = (Math.PI / 3) * k;
                    const px = sn.x + Math.cos(ang) * r * 1.05;
                    const py = sn.y + Math.sin(ang) * r * 1.05;
                    if (k === 0) ctx.moveTo(px, py);
                    else ctx.lineTo(px, py);
                }
                ctx.closePath();
                ctx.fillStyle = fillCol;
                ctx.fill();
            } else {
                ctx.beginPath();
                ctx.arc(sn.x, sn.y, r, 0, Math.PI * 2);
                ctx.fillStyle = bg;
                ctx.fill();
                ctx.setLineDash([3 / this.camScale, 2 / this.camScale]);
                ctx.strokeStyle = fillCol;
                ctx.lineWidth = 1.7 / this.camScale;
                ctx.stroke();
                ctx.setLineDash([]);
            }

            // Separate outer status ring (never obscures underlying node type fill!)
            if (n.lifecycle === "superseded") {
                ctx.beginPath();
                ctx.arc(sn.x, sn.y, r + 3.2 / this.camScale, 0, Math.PI * 2);
                ctx.setLineDash([3 / this.camScale, 2 / this.camScale]);
                ctx.strokeStyle = colors.superseded;
                ctx.lineWidth = 1.7 / this.camScale;
                ctx.stroke();
                ctx.setLineDash([]);
            } else if (n.lifecycle === "conflicting") {
                ctx.beginPath();
                ctx.arc(sn.x, sn.y, r + 3.2 / this.camScale, 0, Math.PI * 2);
                ctx.setLineDash([1.8 / this.camScale, 2.2 / this.camScale]);
                ctx.strokeStyle = colors.finding;
                ctx.lineWidth = 1.7 / this.camScale;
                ctx.stroke();
                ctx.setLineDash([]);
            } else if (n.verification === "verified" && n.layer === "episodic") {
                ctx.beginPath();
                ctx.arc(sn.x, sn.y, r + 3.2 / this.camScale, 0, Math.PI * 2);
                ctx.strokeStyle = colors.verified_evidence;
                ctx.lineWidth = 1.8 / this.camScale;
                ctx.stroke();
            }

            if (isSel || isHov) {
                ctx.beginPath();
                ctx.arc(sn.x, sn.y, r + 6 / this.camScale, 0, Math.PI * 2);
                ctx.strokeStyle = isSel ? accentCol : textCol;
                ctx.lineWidth = (isSel ? 2.1 : 1.3) / this.camScale;
                ctx.stroke();
            }
        }

        ctx.restore();

        // Semantic zoom + priority-sorted AABB collision-free label rendering
        let labelsDrawn = 0;
        let labelOverlapPairs = 0;
        const placed: [number, number, number, number][] = [];
        const activeFocusNode = (this.hoveredId ? this.simNodeMap.get(this.hoveredId) : null)
            ?? (this.selectedId ? this.simNodeMap.get(this.selectedId) : null);

        const showBaseLabels = !this.cfg.performance.adaptiveRendering || this.camScale >= dCfg.labelThreshold || this.simNodes.length <= 45 || Boolean(activeId);
        if (showBaseLabels || activeFocusNode) {
            ctx.save();
            ctx.scale(dpr, dpr);
            const fontPx = Math.round(dCfg.labelSize);
            ctx.font = `${fontPx}px ${cs.getPropertyValue("--font-interface").trim() || "sans-serif"}`;
            ctx.textAlign = "center";
            ctx.textBaseline = "top";

            const priority = (sn: SimNode) => {
                if (sn.data.id === this.selectedId || sn.data.id === this.hoveredId) return 1000;
                if (sn.data.kind === "repository" || sn.data.id.startsWith("cluster:")) return 900;
                if (activeNeighbors?.has(sn.data.id)) return 700 + sn.degree;
                if (sn.data.kind === "directory" || sn.data.kind === "package") return 520 + sn.degree;
                if (sn.data.layer === "episodic" || sn.data.layer === "historical") return 420 + sn.degree;
                if (sn.data.layer === "git") return 340 + sn.degree;
                if (sn.data.kind === "file" || sn.data.kind === "module") return 200 + sn.degree;
                return sn.degree;
            };
            const ordered = [...this.simNodes].sort((a, b) => priority(b) - priority(a));
            const maxLabels = this.cfg.performance.adaptiveRendering ? (this.camScale < 0.5 ? 24 : this.simNodes.length > 220 ? 44 : 84) : 220;

            for (const sn of ordered) {
                const isFocus = sn.data.id === this.selectedId || sn.data.id === this.hoveredId;
                if (isFocus) continue; // Drawn last with COMPLETE label pill on top!
                if (!showBaseLabels) break;
                if (placed.length >= maxLabels) break;
                const lit = !activeId || sn.data.id === activeId || (activeNeighbors?.has(sn.data.id) ?? false);
                if (activeId && !lit) continue;
                // Semantic zoom tier gating
                if (this.camScale < 0.45 && !isAnchorKind(sn.data.kind) && !sn.data.id.startsWith("cluster:") && !activeNeighbors?.has(sn.data.id)) continue;

                const sx = sn.x * this.camScale + this.camX;
                const sy = (sn.y + sn.radius) * this.camScale + this.camY + 5;
                if (sx < -40 || sx > width + 40 || sy < -16 || sy > height + 16) continue;
                const rawLbl = sn.data.kind === "git_commit" && sn.data.shortSha
                    ? `${sn.data.shortSha} ${sn.data.label}` : sn.data.label;
                const lbl = rawLbl.length > 26 ? `${rawLbl.slice(0, 24)}…` : rawLbl;
                const tw = ctx.measureText(lbl).width + 8;
                const th = fontPx + 4;
                const bx1 = sx - tw / 2, bx2 = sx + tw / 2, by1 = sy, by2 = sy + th;
                if (placed.some(([x1, y1, x2, y2]) => bx1 < x2 && bx2 > x1 && by1 < y2 && by2 > y1)) continue;
                placed.push([bx1, by1, bx2, by2]);
                labelsDrawn++;
                ctx.lineWidth = 3;
                ctx.lineJoin = "round";
                ctx.strokeStyle = bg;
                ctx.strokeText(lbl, sx, sy);
                ctx.fillStyle = (isAnchorKind(sn.data.kind) || sn.data.id.startsWith("cluster:")) ? textCol : mutedCol;
                ctx.fillText(lbl, sx, sy);
            }

            // Always reveal the COMPLETE untruncated label for hovered/selected node in a crisp pill on top!
            if (activeFocusNode) {
                const sn = activeFocusNode;
                const sx = sn.x * this.camScale + this.camX;
                const sy = (sn.y + sn.radius) * this.camScale + this.camY + 8;
                const fullLbl = sn.data.kind === "git_commit" && sn.data.shortSha
                    ? `${sn.data.shortSha} ${sn.data.label}` : sn.data.label;
                const tw = ctx.measureText(fullLbl).width + 14;
                const th = fontPx + 8;
                const px = Math.max(8, Math.min(width - tw - 8, sx - tw / 2));
                const py = Math.max(8, Math.min(height - th - 8, sy));
                ctx.fillStyle = bgIsLight ? "#FFFFFF" : "#1E222A";
                ctx.strokeStyle = accentCol;
                ctx.lineWidth = 1.4;
                ctx.beginPath();
                ctx.rect(px, py, tw, th);
                ctx.fill();
                ctx.stroke();
                ctx.fillStyle = textCol;
                ctx.textBaseline = "middle";
                ctx.fillText(fullLbl, px + tw / 2, py + th / 2);
                labelsDrawn++;
            }
            ctx.restore();
        }

        // Compute exact layout quality telemetry (O(N) via SpatialGrid for overlaps).
        let nodeOverlapPairs = 0;
        const oGrid = new SpatialGrid(48);
        for (let i = 0; i < this.simNodes.length; i++) oGrid.insert(i, this.simNodes[i].x, this.simNodes[i].y);
        for (let i = 0; i < this.simNodes.length; i++) {
            const a = this.simNodes[i];
            oGrid.queryNeighbors(a.x, a.y, a.radius + 24, (j) => {
                if (j <= i) return;
                const b = this.simNodes[j];
                const md = a.radius + b.radius;
                const dx = b.x - a.x, dy = b.y - a.y;
                if (dx * dx + dy * dy < md * md) nodeOverlapPairs++;
            });
        }
        let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
        for (const s of this.simNodes) {
            const sx = s.x * this.camScale + this.camX, sy = s.y * this.camScale + this.camY;
            if (sx < minX) minX = sx; if (sx > maxX) maxX = sx;
            if (sy < minY) minY = sy; if (sy > maxY) maxY = sy;
        }
        const uw = this.simNodes.length ? Math.max(0, Math.min(width, maxX) - Math.max(0, minX)) : 0;
        const uh = this.simNodes.length ? Math.max(0, Math.min(height, maxY) - Math.max(0, minY)) : 0;
        const utilPct = width * height > 0 ? Math.round((uw * uh) / (width * height) * 1000) / 10 : 0;
        for (let i = 0; i < placed.length; i++) {
            for (let j = i + 1; j < placed.length; j++) {
                const [a1, a2, a3, a4] = placed[i], [b1, b2, b3, b4] = placed[j];
                if (a1 < b3 && a3 > b1 && a2 < b4 && a4 > b2) labelOverlapPairs++;
            }
        }
        this.recordMetrics({
            lastRenderMs: Math.round((performance.now() - t0) * 100) / 100,
            nodeOverlapPairs,
            nodeOverlapPct: this.simNodes.length > 0 ? Math.round((nodeOverlapPairs / Math.max(1, this.simNodes.length)) * 1000) / 10 : 0,
            labelOverlapPairs,
            labelsDrawn,
            canvasUtilizationPct: utilPct,
        });
    }

    private selectExplorerNode(node: ExplorerNode) {
        this.selectedId = node.id;
        this.state.selected = node.id;
        this.state.rightOpen = true;
        this.applyPanelClasses();
        this.drawCanvas();
        void this.renderExplorerInspector(node);
    }

    private async renderExplorerInspector(node: ExplorerNode) {
        const token = ++this.inspectorEpoch;
        const panel = this.rightPanel;
        panel.empty();

        // Compact header with Pin & Close buttons
        const hdr = panel.createDiv({ cls: "trace-inspector-header" });
        hdr.createSpan({ cls: "trace-section-title", text: `${node.layer} · ${node.kind.replaceAll("_", " ")}` });
        const hBtns = hdr.createDiv({ cls: "trace-topbar-group" });
        const pinBtn = control(hBtns, this.state.inspectorPinned ? "Pinned" : "Pin", () => {
            this.state.inspectorPinned = !this.state.inspectorPinned;
            pinBtn.toggleClass("is-active", this.state.inspectorPinned);
            pinBtn.setText(this.state.inspectorPinned ? "Pinned" : "Pin");
            this.save();
        }, { title: "Keep inspector open" });
        pinBtn.toggleClass("is-active", this.state.inspectorPinned);
        control(hBtns, "×", () => {
            this.selectedId = null;
            this.state.rightOpen = false;
            this.state.inspectorPinned = false;
            this.applyPanelClasses();
            this.drawCanvas();
            this.save();
        }, { title: "Close inspector" });

        panel.createEl("h3", { cls: "trace-inspector-heading", text: node.label });
        if (node.path) {
            panel.createDiv({ cls: "trace-inspector-sub", text: node.line ? `${node.path}:${node.line}` : node.path });
        } else if (node.kind === "git_commit") {
            panel.createDiv({ cls: "trace-inspector-sub", text: node.originalId });
        }

        // Four-dimension independent badges
        const badges = panel.createDiv({ cls: "trace-badge-row" });
        const addBadge = (prefix: string, val: string) => {
            const cls = val === "current" || val === "verified" || val === "active" || val === "resolved" ? "is-good"
                : val === "superseded" || val === "missing" || val === "conflicting" ? "is-bad"
                : val === "changed" || val === "relocated" || val === "ambiguous" ? "is-warn"
                : "is-info";
            badges.createSpan({ cls: `trace-badge ${cls}`, text: `${prefix}: ${val}` });
        };
        addBadge("id", node.identityStatus);
        if (node.freshness && node.freshness !== "unknown") addBadge("fresh", node.freshness);
        if (node.lifecycle && node.lifecycle !== "unknown") addBadge("life", node.lifecycle);
        if (node.verification && node.verification !== "unknown") addBadge("ver", node.verification);

        // Actions
        const actions = panel.createDiv({ cls: "trace-actions" });
        control(actions, "Focus local", () => {
            this.state.scope = "local";
            this.state.focusId = node.id;
            this.expandedNodes.add(node.id);
            this.updateScopeButtons();
            void this.refreshExplorerGraph();
        });
        control(actions, "Expand neighbors", () => {
            this.expandedNodes.add(node.id);
            void this.refreshExplorerGraph();
        });
        const nodeCluster = clusterOf(node);
        if (node.id.startsWith("cluster:")) {
            const ck = node.originalId;
            control(actions, "Expand cluster", () => {
                this.collapsedClusters.delete(ck);
                this.applyClusterProjection();
            });
        } else if (node.kind !== "repository") {
            control(actions, this.isolatedCluster === nodeCluster ? "Exit isolation" : "Isolate cluster", () => {
                this.isolatedCluster = this.isolatedCluster === nodeCluster ? null : nodeCluster;
                this.applyClusterProjection();
            });
            control(actions, "Collapse cluster", () => {
                this.collapsedClusters.add(nodeCluster);
                this.applyClusterProjection();
            });
        }
        if (node.openable && node.path) {
            control(actions, "Open source", () => { void this.source(node.path!, node.line ?? null, true); });
            control(actions, "Source folder", () => this.chooseSourceFolder(this.state.project));
        }

        // Provenance / Metadata KV
        const kv = panel.createDiv({ cls: "trace-kv-list" });
        const row = (k: string, v: string | null | undefined) => {
            if (!v) return;
            kv.createSpan({ cls: "trace-kv-key", text: k });
            kv.createSpan({ cls: "trace-kv-val", text: v });
        };
        row("Record ID", node.originalId);
        row("Provenance", node.provenance);
        row("Availability", node.availability);
        if (node.author) row("Author", node.author);
        row("Event time", node.eventTime ?? null);
        row("Recorded", node.recordedTime ?? node.timestamp ?? null);
        row("Commit time", node.commitTime ?? null);
        if (node.layer === "episodic") row("Origin", node.isInferred ? "Inferred relationship" : "Recorded by TRACE");
        if (node.originalPath && node.resolvedPath && node.originalPath !== node.resolvedPath) {
            row("Original path", node.originalPath);
            row("Current path", node.resolvedPath);
            row("Relocation", node.relocationEvidence ?? "evidence-backed");
        }
        if (node.originalSymbol) row("Symbol", node.originalSymbol);
        if (node.sessionId) row("Session", node.sessionId);
        if (node.role) row("Role", node.role);
        if (node.contentExported === false) {
            panel.createDiv({ cls: "trace-note-box", text: "Raw transcript body is intentionally NOT exported to this vault. Use the verified local CLI command below." });
        }
        if (node.layer === "git") {
            panel.createDiv({ cls: "trace-note-box", text: "Historical Git commit metadata (working-tree files may differ from this commit snapshot)." });
            if (node.parents && node.parents.length > 0) {
                const pSec = panel.createDiv({ cls: "trace-section" });
                pSec.createDiv({ cls: "trace-section-title", text: `Parent Commits · ${node.parents.length}` });
                for (const psha of node.parents) {
                    control(pSec, psha.slice(0, 12), () => { void this.jumpToNode(`git:${psha.slice(0, 16)}`); });
                }
            }
            if (node.changedFiles && node.changedFiles.length > 0) {
                const fSec = panel.createDiv({ cls: "trace-section" });
                fSec.createDiv({ cls: "trace-section-title", text: `Changed Files · ${node.changedFileCount ?? node.changedFiles.length}` });
                for (const cf of node.changedFiles) {
                    const fRow = fSec.createDiv({ cls: "trace-file-change-row" });
                    fRow.createSpan({ cls: "trace-file-change-status", text: cf.status });
                    const txt = cf.oldPath ? `${cf.oldPath} → ${cf.path}` : cf.path;
                    fRow.createSpan({ text: txt });
                }
            }
        }
        if (node.candidatePaths && node.candidatePaths.length > 0) {
            panel.createDiv({ cls: "trace-note-box", text: `Ambiguous candidates: ${node.candidatePaths.join(", ")}` });
        }
        for (const note of node.notes ?? []) panel.createDiv({ cls: "trace-note-box", text: note });
        if (node.supersededBy) {
            control(panel, `Superseded by event #${node.supersededBy}`, () => { void this.jumpToNode(`ev:${node.supersededBy}`); });
        }
        if (node.command) this.historyCommand(panel, node.command);

        if (!this.data?.hasExplorer) return;
        const inc = await this.data.getIncidentEdges(node.id);
        if (token !== this.inspectorEpoch) return;
        if (inc.length > 0) {
            const sec = panel.createDiv({ cls: "trace-section" });
            sec.style.marginTop = "8px";
            sec.createDiv({ cls: "trace-section-title", text: `Relationships · ${inc.length}` });
            const list = sec.createDiv({ cls: "trace-rel-list" });
            for (const edge of inc.slice(0, 40)) {
                const peerId = edge.dir === "out" ? edge.target : edge.source;
                const peer = await this.data.getNode(peerId);
                if (token !== this.inspectorEpoch) return;
                const btn = control(list, "", () => { if (peer) this.selectExplorerNode(peer); }, { cls: "trace-rel-item" });
                btn.createSpan({
                    cls: "trace-rel-kind",
                    text: `${edge.dir === "out" ? "→" : "←"} ${edge.kind.replaceAll("_", " ")} · ${edge.resolutionStatus}`,
                });
                btn.createSpan({ text: peer?.label ?? peerId });
                if (edge.evidenceReference && /^ev_[0-9a-f]{32}$/.test(edge.evidenceReference)) {
                    this.historyCommand(sec, `trace evidence ${edge.evidenceReference}`);
                }
            }
        }
    }

    private async jumpToNode(id: string) {
        if (!this.data?.hasExplorer) return;
        const t0 = performance.now();
        const node = await this.data.getNode(id);
        if (!node) return;
        this.layers.add(node.layer);
        const cb = this.layerCheckEls.get(node.layer);
        if (cb) cb.checked = true;
        this.expandedNodes.add(node.id);
        this.selectedId = node.id;
        this.state.scope = "local";
        this.state.focusId = node.id;
        this.state.rightOpen = true;
        this.updateScopeButtons();
        this.applyPanelClasses();
        await this.refreshExplorerGraph();
        await this.renderExplorerInspector(node);
        this.recordMetrics({ lastExpandMs: Math.round((performance.now() - t0) * 10) / 10 });
    }

    private async runExplorerSearch(raw: string) {
        const data = this.data;
        if (!data?.hasExplorer) return;
        const q = raw.trim();
        const token = ++this.searchEpoch;
        this.searchHits.empty();
        this.searchHits.hidden = !q;
        if (!q) return;
        const hits = await data.searchAll(q, 24);
        if (token !== this.searchEpoch) return;
        if (!hits.length) {
            this.searchHits.createDiv({ cls: "trace-inspector-sub", text: "No matches." });
            return;
        }
        for (const item of hits) {
            const btn = control(this.searchHits, "", () => { void this.jumpToNode(item.id); }, { cls: "trace-search-hit" });
            btn.createSpan({ text: item.label });
            btn.createSpan({ cls: "trace-search-hit-meta", text: `${item.layer} · ${item.kind}${item.path ? ` · ${item.path}` : ""}` });
        }
    }

    private async renderTimeline() {
        const data = this.data;
        if (!data?.hasExplorer) return;
        this.timelineDrawer.empty();
        this.timelineDrawer.createDiv({ cls: "trace-section-title", text: "Chronological Recorded History (event / recorded / commit time)" });
        const entries = await data.explorerTimeline();
        if (!entries.length) {
            this.timelineDrawer.createDiv({ cls: "trace-inspector-sub", text: "No dated events or Git commits recorded." });
            return;
        }
        const list = this.timelineDrawer.createDiv({ cls: "trace-timeline-list" });
        for (const e of entries.slice(0, 150)) {
            const row = control(list, "", () => { void this.jumpToNode(e.nodeId); }, { cls: "trace-timeline-row" });
            const ts = e.eventTime ?? e.recordedTime ?? e.commitTime;
            row.createSpan({ cls: "trace-timeline-time", text: ts ? ts.slice(0, 16).replace("T", " ") : "unknown time" });
            row.createSpan({ cls: "trace-count-pill", text: e.kind });
            row.createSpan({ text: e.label });
        }
    }

    private async renderUnassigned() {
        const data = this.data;
        if (!data?.hasExplorer) return;
        this.unassignedContainer.empty();
        const ua = await data.explorerUnassigned();
        if (!ua.events.length && !ua.sessions.length) {
            this.unassignedContainer.createDiv({ cls: "trace-inspector-sub", text: "No unassigned memories." });
            return;
        }
        for (const id of [...ua.events, ...ua.sessions]) {
            const node = await data.getNode(id);
            if (!node) continue;
            const btn = control(this.unassignedContainer, "", () => { void this.jumpToNode(id); }, { cls: "trace-search-hit" });
            btn.createSpan({ text: node.label });
            btn.createSpan({ cls: "trace-search-hit-meta", text: `${node.layer} · ${node.kind}` });
        }
    }

    // =========================================================================
    // Preserved v1 Tree View (100% backward-compatible)
    // =========================================================================
    private installTreePan() {
        let drag: { id: number; x: number; y: number; left: number; top: number } | undefined;
        this.viewport.addEventListener("pointerdown", (event) => {
            if (event.button !== 0 || (event.target as Element).closest("button")) return;
            drag = { id: event.pointerId, x: event.clientX, y: event.clientY, left: this.viewport.scrollLeft, top: this.viewport.scrollTop };
            this.viewport.setPointerCapture(event.pointerId);
            this.viewport.addClass("is-panning");
        });
        this.viewport.addEventListener("pointermove", (event) => {
            if (!drag || drag.id !== event.pointerId) return;
            this.viewport.scrollLeft = drag.left + drag.x - event.clientX;
            this.viewport.scrollTop = drag.top + drag.y - event.clientY;
        });
        this.viewport.addEventListener("lostpointercapture", () => {
            drag = undefined;
            this.viewport.removeClass("is-panning");
        });
    }

    private changedTree() { this.save(); void this.renderTree(); }
    private sayTree(text: string) { this.message.setText(text); this.message.hidden = !text; }

    private zoomTree(delta: number) {
        this.state.zoom = delta ? Math.max(0.4, Math.min(1.6, this.state.zoom + delta)) : 1;
        this.changedTree();
    }

    private async searchTree(raw: string) {
        const data = this.data;
        const query = raw.trim().replace(/\\/g, "/");
        const token = ++this.searchEpoch;
        this.results.empty();
        this.results.hidden = !query;
        if (!query || !data) return;
        this.results.createSpan({ text: "Searching…" });
        try {
            const found = await data.search(query);
            if (token !== this.searchEpoch) return;
            this.results.empty();
            control(this.results, "Close", () => { this.results.hidden = true; });
            if (!found.length) this.results.createSpan({ text: "No matching symbols or paths." });
            for (const node of found) {
                const button = control(this.results, `${entityLabel(node, data.meta.name)} · ${node.kind}`, () => this.focusTree(node.id));
                button.createSpan({ text: node.line ? `${node.path}:${node.line}` : node.path, cls: "trace-result-path" });
            }
        } catch (error) {
            if (token === this.searchEpoch) this.results.setText(error instanceof Error ? error.message : "Search failed.");
        }
    }

    private selectTree(id: string) {
        this.state.selected = id;
        this.linkPage = 0;
        this.changedTree();
    }

    private focusTree(id: string) {
        this.state.root = id;
        this.results.hidden = true;
        this.viewport.scrollTo(0, 0);
        this.selectTree(id);
    }

    private toggleTree(id: string) {
        const expanded = new Set(this.state.expanded);
        if (expanded.has(id)) expanded.delete(id);
        else expanded.add(id);
        this.state.expanded = [...expanded];
        this.changedTree();
    }

    private async layoutTree(data: Snapshot, root: Entity, token: number) {
        const visible: Positioned[] = [];
        const controls: { id: string; offset: number; label: string; x: number; y: number }[] = [];
        const seen = new Set<string>();
        const expanded = new Set(this.state.expanded);
        const stack: ({ node: Entity; parent?: string; depth: number } |
            { id: string; offset: number; label: string; depth: number })[] = [{ node: root, depth: 0 }];
        let row = 0;
        while (stack.length && row < MAX_VISIBLE_TREE) {
            if (token !== this.epoch) break;
            const entry = stack.pop()!;
            const x = 24 + DX * entry.depth;
            const y = 24 + DY * row;
            if ("offset" in entry) {
                controls.push({ ...entry, x, y });
                row++;
                continue;
            }
            if (seen.has(entry.node.id)) continue;
            seen.add(entry.node.id);
            visible.push({ ...entry, x, y });
            row++;
            if (!entry.node.children || !expanded.has(entry.node.id)) continue;
            const branch = await data.branch(entry.node.id);
            const children = branch?.children ?? [];
            const offset = Math.min(this.pages.get(entry.node.id) ?? 0, Math.max(0, Math.floor((children.length - 1) / PAGE) * PAGE));
            const end = Math.min(children.length, offset + PAGE);
            const depth = entry.depth + 1;
            if (end < children.length) stack.push({ id: entry.node.id, offset: end, label: "Next children →", depth });
            for (let index = end - 1; index >= offset; index--) {
                stack.push({ node: children[index], parent: entry.node.id, depth });
            }
            if (offset > 0) stack.push({ id: entry.node.id, offset: offset - PAGE, label: "← Previous children", depth });
        }
        return { visible, controls, clipped: stack.length > 0 };
    }

    private async ancestryTree(data: Snapshot, selected: Entity, token: number) {
        const path: Entity[] = [selected];
        const seen = new Set([selected.id]);
        let parent = selected.parent;
        while (parent && !seen.has(parent) && token === this.epoch) {
            seen.add(parent);
            const branch = await data.branch(parent);
            if (!branch) break;
            path.push(branch.node);
            parent = branch.node.parent;
        }
        return path.reverse();
    }

    private async renderTree() {
        const data = this.data;
        if (!data) return;
        const token = ++this.epoch;
        try {
            const root = (await data.branch(this.state.root) ?? await data.branch(data.meta.root))?.node;
            if (!root) throw new Error("The graph root is missing.");
            const selected = (await data.branch(this.state.selected))?.node ?? root;
            if (token !== this.epoch) return;
            this.state.root = root.id;
            this.state.selected = selected.id;
            const [layout, ancestry, links] = await Promise.all([
                this.layoutTree(data, root, token), this.ancestryTree(data, selected, token), data.links(selected.id),
            ]);
            if (token !== this.epoch) return;
            this.drawTree(data, selected, layout, links);
            this.detailsTree(data, selected, links);
            this.breadcrumbs.empty();
            for (const node of ancestry) control(this.breadcrumbs, entityLabel(node, data.meta.name), () => this.focusTree(node.id));
            this.counts.setText(`${layout.visible.length} shown · ${data.meta.nodeCount.toLocaleString()} entities · ${data.meta.edgeCount.toLocaleString()} links`);
            this.zoomLabel.setText(`${Math.round(this.state.zoom * 100)}%`);
            this.sayTree(layout.clipped ? "View limit reached. Select a node and use Focus branch to continue." : "");
        } catch (error) {
            if (token === this.epoch) this.sayTree(error instanceof Error ? error.message : "The graph could not be displayed.");
        }
    }

    private drawTree(data: Snapshot, selected: Entity, layout: Awaited<ReturnType<GraphView["layoutTree"]>>, links: Links) {
        const { visible, controls } = layout;
        const nodes = new Map(visible.map((entry) => [entry.node.id, entry]));
        const width = Math.max(...[...visible, ...controls].map((entry) => entry.x)) + WIDTH + 36;
        const height = Math.max(...[...visible, ...controls].map((entry) => entry.y)) + HEIGHT + 36;
        this.canvas.empty();
        this.canvas.style.width = `${width * this.state.zoom}px`;
        this.canvas.style.height = `${height * this.state.zoom}px`;
        const world = this.canvas.createDiv({ cls: "trace-world" });
        world.style.width = `${width}px`;
        world.style.height = `${height}px`;
        world.style.transform = `scale(${this.state.zoom})`;
        const doc = world.ownerDocument;
        const svg = world.appendChild(doc.createElementNS(SVG, "svg"));
        svg.classList.add("trace-wires");
        svg.setAttribute("width", String(width));
        svg.setAttribute("height", String(height));
        svg.setAttribute("aria-hidden", "true");
        const arrowId = `trace-link-${crypto.randomUUID()}`;
        const marker = svg.appendChild(doc.createElementNS(SVG, "defs")).appendChild(doc.createElementNS(SVG, "marker"));
        for (const [name, value] of Object.entries({ id: arrowId, viewBox: "0 0 8 8", refX: "7", refY: "4",
            markerWidth: "6", markerHeight: "6", orient: "auto" })) marker.setAttribute(name, value);
        marker.appendChild(doc.createElementNS(SVG, "path")).setAttribute("d", "M0 0L8 4L0 8Z");
        const wire = (from: Positioned, to: Positioned, cross: boolean) => {
            const start = from.x + WIDTH;
            const end = to.x;
            const y1 = from.y + HEIGHT / 2;
            const y2 = to.y + HEIGHT / 2;
            const bend = cross ? Math.max(start, end) + 30 : (start + end) / 2;
            const path = svg.appendChild(doc.createElementNS(SVG, "path"));
            path.setAttribute("d", `M ${start} ${y1} C ${bend} ${y1} ${bend} ${y2} ${end} ${y2}`);
            path.classList.add(cross ? "trace-wire-cross" : "trace-wire-tree");
            if (cross) path.setAttribute("marker-end", `url(#${arrowId})`);
        };
        for (const entry of visible) {
            const parent = entry.parent ? nodes.get(entry.parent) : undefined;
            if (parent) wire(parent, entry, false);
        }
        const center = nodes.get(selected.id);
        if (center && this.state.cross) {
            for (const [list, inbound] of [[links.incoming, true], [links.outgoing, false]] as const) {
                const drawn = new Set<string>();
                for (const [id] of list) {
                    const peer = nodes.get(id);
                    if (!peer || peer === center || drawn.has(id)) continue;
                    drawn.add(id);
                    wire(inbound ? peer : center, inbound ? center : peer, true);
                }
            }
        }
        for (const entry of visible) {
            const node = entry.node;
            const selectedHere = node.id === selected.id;
            const label = entityLabel(node, data.meta.name);
            const card = world.createDiv({ cls: `trace-node${GROUPS.has(node.kind) ? " is-group" : ""}${selectedHere ? " is-selected" : ""}` });
            card.style.left = `${entry.x}px`;
            card.style.top = `${entry.y}px`;
            const select = control(card, label, () => this.selectTree(node.id), { cls: "trace-node-label" });
            select.title = node.path;
            select.createSpan({ cls: "trace-kind", text: node.kind });
            if (node.children) {
                const openNode = this.state.expanded.includes(node.id);
                control(card, openNode ? "−" : "+", () => this.toggleTree(node.id), {
                    cls: "trace-node-toggle", title: `${openNode ? "Collapse" : "Expand"} ${label}`,
                });
            }
        }
        for (const entry of controls) {
            const button = control(world, entry.label, () => {
                this.pages.set(entry.id, entry.offset);
                this.changedTree();
            }, { cls: "trace-more" });
            button.style.left = `${entry.x}px`;
            button.style.top = `${entry.y}px`;
        }
    }

    private detailsTree(data: Snapshot, node: Entity, links: Links) {
        const panel = this.inspector;
        panel.empty();
        panel.createSpan({ cls: "trace-kind", text: node.kind });
        panel.createEl("h3", { text: entityLabel(node, data.meta.name) });
        if (node.path !== ".") panel.createDiv({ cls: "trace-detail-path", text: node.line ? `${node.path}:${node.line}` : node.path });
        const actions = panel.createDiv({ cls: "trace-actions" });
        if (node.parent) control(actions, "Go to parent", () => this.focusTree(node.parent!));
        if (this.state.root !== node.id) control(actions, "Focus branch", () => this.focusTree(node.id));
        if (node.openable) {
            control(actions, "Open source", () => { void this.source(node.path, node.line, node.openable); });
            control(actions, "Source folder", () => this.chooseSourceFolder(this.state.project));
        }
        if (data.meta.history) {
            const history = panel.createEl("details", { cls: "trace-history" });
            history.createEl("summary", { text: "Engineering history" });
            history.addEventListener("toggle", () => {
                if (history.open && history.children.length === 1) void this.showHistoryTree(history, data, node.id);
            });
        }
        if (!this.state.cross) return;
        const length = Math.max(links.incoming.length, links.outgoing.length);
        const offset = Math.min(this.linkPage * PAGE, Math.max(0, Math.floor((length - 1) / PAGE) * PAGE));
        for (const [title, list] of [["Incoming", links.incoming], ["Outgoing", links.outgoing]] as const) {
            if (!list.length) continue;
            panel.createEl("h4", { text: `${title} · ${list.length}` });
            const section = panel.createDiv({ cls: "trace-link-list" });
            for (const [id, kind, confidence, path, line, column, openable, peerName] of list.slice(offset, offset + PAGE)) {
                const row = section.createDiv({ cls: "trace-reference" });
                const relationship = kind.replaceAll("_", " ").toLowerCase();
                control(row, `${relationship} · ${peerName}`, () => this.focusTree(id));
                const label = line ? `${path}:${line}${column ? `:${column}` : ""}` : path;
                if (line && openable) control(row, label, () => { void this.source(path, line, openable); }, { cls: "trace-site" });
                else row.createSpan({ text: label, cls: "trace-site" });
                row.createSpan({ text: confidence, cls: "trace-kind" });
            }
        }
    }

    private async showHistoryTree(container: HTMLDetailsElement, data: Snapshot, id: string) {
        const body = container.createDiv({ text: "Loading history…" });
        try {
            const events = await data.history(id);
            body.empty();
            if (!events.length) {
                body.setText("No engineering records are attached to this entity.");
                return;
            }
            for (const item of events) {
                const ev = body.createEl("details");
                ev.createEl("summary", { text: `#${item.id} · ${item.relationship.replaceAll("_", " ").toLowerCase()} · ${item.supersededBy ? "superseded" : item.status}` });
                ev.createDiv({ text: `Snapshot freshness · ${item.freshness}` });
                this.historyCommand(ev, `trace graph --event ${item.id}`);
                for (const src of item.evidence) {
                    if (src.reference && /^ev_[0-9a-f]{32}$/.test(src.reference)) {
                        this.historyCommand(ev, `trace evidence ${src.reference}`);
                    }
                }
            }
        } catch {
            body.setText("History could not be loaded. Refresh the snapshot.");
        }
    }

    private historyCommand(parent: HTMLElement, command: string) {
        const row = parent.createDiv({ cls: "trace-history-command" });
        row.createEl("code", { text: command });
        control(row, "Copy", () => {
            void row.ownerDocument.defaultView?.navigator.clipboard.writeText(command)
                .then(() => new Notice("TRACE command copied. Run it from the project."), () => new Notice("Copy the displayed command."));
        }, { title: "Copy TRACE command" });
    }

    private dialog(title: string): HTMLDialogElement {
        const dialog = this.contentEl.createEl("dialog", { cls: "trace-source-modal", attr: { "aria-label": title } });
        const header = dialog.createDiv({ cls: "trace-dialog-header" });
        header.createEl("h3", { text: title });
        control(header, "Close", () => dialog.close());
        dialog.addEventListener("close", () => dialog.remove(), { once: true });
        dialog.addEventListener("keydown", (event) => {
            if (event.key === "Escape") { event.stopPropagation(); dialog.close(); }
        });
        return dialog;
    }

    private chooseSourceFolder(project: string, done?: () => void) {
        const dialog = this.dialog("Connect the source folder");
        dialog.createEl("p", { text: "Choose the local repository root. TRACE reads a file only when you open it." });
        const form = dialog.createEl("form", { cls: "trace-source-form" });
        const input = form.createEl("input", { type: "text", attr: { "aria-label": "Local repository folder" } });
        input.value = this.plugin.sourceRoot(project);
        const button = form.createEl("button", { text: "Connect", attr: { type: "submit" } });
        const status = dialog.createDiv({ attr: { role: "status" } });
        form.addEventListener("submit", (event) => {
            event.preventDefault();
            button.disabled = true;
            void this.plugin.connectSource(project, input.value).then(() => {
                if (!dialog.open) return;
                dialog.close();
                done?.();
            }).catch((error: Error) => { status.setText(error.message); button.disabled = false; });
        });
        dialog.showModal();
        input.focus();
    }

    private async source(relPath: string, line: number | null, openable: boolean) {
        const project = this.state.project;
        if (!this.plugin.sourceRoot(project)) {
            this.chooseSourceFolder(project, () => { void this.source(relPath, line, openable); });
            return;
        }
        const dialog = this.dialog(relPath);
        const status = dialog.createDiv({ text: "Opening source…", attr: { role: "status" } });
        dialog.showModal();
        try {
            const lines = (await this.plugin.readSource(project, relPath, openable)).split(/\r?\n/);
            if (!dialog.open) return;
            const focus = Math.min(lines.length, Math.max(1, line ?? 1));
            const from = Math.max(1, focus - 70);
            const to = Math.min(lines.length, focus + 130);
            status.setText(`Current working file · lines ${from}–${to} of ${lines.length}`);
            const pre = dialog.createEl("pre", { cls: "trace-source" });
            let highlighted: HTMLElement | undefined;
            for (let number = from; number <= to; number++) {
                const row = pre.createDiv({ cls: number === focus ? "trace-source-line is-current" : "trace-source-line" });
                row.createSpan({ cls: "trace-source-number", text: String(number) });
                row.createSpan({ text: lines[number - 1] });
                if (number === focus) highlighted = row;
            }
            highlighted?.scrollIntoView({ block: "center" });
        } catch (error) {
            status.setText(error instanceof Error ? error.message : "The source file could not be opened.");
        }
    }
}

export = TraceGraphPlugin;
