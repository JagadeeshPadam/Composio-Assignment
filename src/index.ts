/**
 * Tool Dependency Graph Builder — Composio
 *
 * This is the TypeScript entrypoint that demonstrates fetching tools from
 * the Composio API and building a structured dependency graph.
 *
 * The actual full pipeline is in:
 *   - fetch_tools.py   — fetches all tools from Composio API
 *   - build_graph.py   — builds dependency graph (4-layer analysis)
 *   - index.html       — interactive D3.js visualizer
 *
 * Run the full pipeline:
 *   python3 fetch_tools.py && python3 build_graph.py
 *   then open index.html in a browser (served via: python3 -m http.server 8080)
 */

import { readFile, writeFile } from "fs/promises";

const COMPOSIO_API_KEY = process.env.COMPOSIO_API_KEY ?? "";
const BASE_URL = "https://backend.composio.dev/api/v2/actions";

interface ToolParam {
  type: string;
  description: string;
  title: string;
  examples?: unknown[];
}

interface SlimTool {
  name: string;
  displayName: string;
  description: string;
  required_params: string[];
  params: Record<string, ToolParam>;
  output_fields: Record<string, ToolParam>;
}

interface DepEdge {
  from: string;
  to: string;
  param: string;
  reason: string;
  confidence: "high" | "medium" | "low";
  method: string;
}

interface DepGraph {
  nodes: Array<{
    id: string;
    displayName: string;
    description: string;
    prefix: string;
    paramCount: number;
    requiredCount: number;
    outputCount: number;
    inDegree: number;
    outDegree: number;
  }>;
  edges: DepEdge[];
  stats: {
    totalNodes: number;
    totalEdges: number;
    byMethod: Record<string, number>;
    byConfidence: Record<string, number>;
  };
}

/**
 * Fetch a single page of tools from Composio API.
 */
async function fetchPage(app: string, page: number, limit = 100) {
  const url = `${BASE_URL}?apps=${app}&limit=${limit}&page=${page}`;
  const resp = await fetch(url, {
    headers: { "x-api-key": COMPOSIO_API_KEY },
  });
  if (!resp.ok) throw new Error(`API error: ${resp.status} ${resp.statusText}`);
  return resp.json() as Promise<{ items: unknown[]; totalPages: number }>;
}

/**
 * Fetch all tools for a given app name.
 */
async function fetchAllTools(appName: string): Promise<unknown[]> {
  console.log(`\nFetching ${appName} tools...`);
  const allTools: unknown[] = [];

  const first = await fetchPage(appName, 1);
  allTools.push(...first.items);
  const total = first.totalPages;
  console.log(`  Page 1/${total} — ${first.items.length} tools`);

  for (let page = 2; page <= total; page++) {
    const data = await fetchPage(appName, page);
    allTools.push(...data.items);
    console.log(`  Page ${page}/${total} — ${data.items.length} tools`);
    await new Promise((r) => setTimeout(r, 100));
  }

  console.log(`✓ Total ${appName} tools: ${allTools.length}`);
  return allTools;
}

/**
 * Load pre-built dependency graph from JSON file.
 */
async function loadGraph(): Promise<DepGraph | null> {
  try {
    const raw = await readFile("dep_graph.json", "utf-8");
    return JSON.parse(raw) as DepGraph;
  } catch {
    console.warn("dep_graph.json not found. Run build_graph.py first.");
    return null;
  }
}

/**
 * Print a summary of the dependency graph.
 */
function printGraphSummary(graph: DepGraph) {
  console.log("\n" + "=".repeat(60));
  console.log("📊 DEPENDENCY GRAPH SUMMARY");
  console.log("=".repeat(60));
  console.log(`  Total tools (nodes): ${graph.stats.totalNodes}`);
  console.log(`  Total dependencies (edges): ${graph.stats.totalEdges}`);
  console.log("\n  By detection method:");
  for (const [method, count] of Object.entries(graph.stats.byMethod ?? {})) {
    console.log(`    ${method.padEnd(15)} ${count}`);
  }
  console.log("\n  By confidence:");
  for (const [conf, count] of Object.entries(graph.stats.byConfidence ?? {})) {
    console.log(`    ${conf.padEnd(10)} ${count}`);
  }

  // Top hub nodes (most connections)
  const topNodes = [...graph.nodes]
    .sort((a, b) => (b.inDegree + b.outDegree) - (a.inDegree + a.outDegree))
    .slice(0, 10);
  console.log("\n  Top hub tools (most dependencies):");
  for (const n of topNodes) {
    console.log(`    ${n.id.padEnd(50)} in:${n.inDegree} out:${n.outDegree}`);
  }

  // Example dependency chains
  console.log("\n  Example dependency chains:");
  const examples = graph.edges
    .filter((e) => e.confidence === "high")
    .slice(0, 5);
  for (const e of examples) {
    console.log(`    ${e.from} → ${e.to}`);
    console.log(`      param: ${e.param} | ${e.reason}`);
  }
  console.log("=".repeat(60));
}

// ─── Main ──────────────────────────────────────────────────────────────────
(async () => {
  if (!COMPOSIO_API_KEY) {
    console.error("Error: COMPOSIO_API_KEY not set");
    process.exit(1);
  }

  // Fetch raw tools and save them
  for (const app of ["GOOGLESUPER", "GITHUB"]) {
    const tools = await fetchAllTools(app);
    await writeFile(
      `${app.toLowerCase()}_tools_raw.json`,
      JSON.stringify(tools, null, 2),
      "utf-8",
    );
    console.log(`✓ Saved ${app.toLowerCase()}_tools_raw.json (${tools.length} tools)`);
  }

  // Load and display the pre-built dep graph
  const graph = await loadGraph();
  if (graph) {
    printGraphSummary(graph);
    console.log("\n✅ Open index.html in a browser to explore the interactive graph!");
    console.log("   (serve with: python3 -m http.server 8080)");
  } else {
    console.log("\nℹ️  Run: python3 build_graph.py  to build the dep_graph.json");
    console.log("   Then open index.html in a browser.");
  }
})();
