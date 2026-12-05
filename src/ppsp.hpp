#pragma once

// Independent C++17/OpenMP implementation for CS-3006, written with AI assistance
// (OpenAI Codex; later fixes and experiment scripts with Claude Code). Algorithm reference: Dong, Li, Gu, Sun, SPAA 2025,
// https://arxiv.org/abs/2506.16488 (Algorithms 1/2, Table 2, Theorem 3.3).
// Optional original Orionet reference checkout: external/Orionet. The code in
// src/ remains separate; adapters/orionet_* call the unmodified upstream kernels.
// C1/C2/C3 are the extensions in the group's proposal, not novelty claims.
// Deliberately function-oriented: plain structs, contiguous arrays, no inheritance.

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <memory>
#include <string>
#include <utility>
#include <vector>

namespace pdc {
using Vertex = std::uint32_t;
using Distance = std::uint64_t;
constexpr Distance INF = std::numeric_limits<Distance>::max() / 4;

inline Distance add_distance(Distance a, Distance b) {
    return a >= INF || b >= INF || a > INF - b ? INF : a + b;
}

struct Edge { Vertex u, v; Distance w; };
struct Query { Vertex source, target; };
struct Graph {
    std::size_t n = 0;
    std::vector<std::size_t> offset;
    std::vector<Vertex> neighbor;
    std::vector<Distance> weight;
    bool unit_weight = true;
};
Graph make_graph(std::size_t n, const std::vector<Edge>& edges);
Graph load_graph(const std::string& path, const std::string& format = "edge",
                 bool unit_weights = false);
std::vector<Query> load_queries(const std::string& path, std::size_t n);
// Output IDs are compact; old_to_new[v] == UINT32_MAX means v was excluded.
Graph largest_component(const Graph& g, std::vector<Vertex>& old_to_new);
void check_query(const Graph& g, Query q);
void save_graph(const Graph& g, const std::string& path);
void randomize_weights(Graph& g, Distance maximum, std::uint64_t seed);
std::vector<Distance> reference_distances(const Graph& g, Vertex source);
int prepare_main(int argc, char** argv);

struct RoundProfile {
    std::size_t query_index = 0, query_count = 1;
    unsigned attempt = 0;
    std::uint64_t round = 0, frontier_vertices = 0, frontier_edges = 0;
    int side = -1;
    bool parallel = false;
    double relaxation_seconds = 0, merge_seconds = 0, atomic_worker_seconds = 0;
};

struct Stats {
    std::uint64_t edges_scanned = 0, vertices_expanded = 0, rounds = 0;
    std::uint64_t parallel_rounds = 0, deferred_queries = 0;
};
void add_stats(Stats& dst, const Stats& src);
struct Result {
    Distance distance = INF;
    Stats stats;
    bool complete = true;
    std::vector<RoundProfile> profile;
};
struct Options {
    int threads = 1;
    Distance delta = 64;
    std::uint64_t parallel_threshold = 2048;
    std::uint64_t work_cap = 20000;
    std::size_t edge_grain = 1024;
    std::string schedule = "dynamic";
    std::string batch_kernel = "bids";
    bool simd = true;
    bool profile = false; // diagnostic only: timers perturb the measured kernel
    std::string upstream_step = "delta";
    std::size_t upstream_rho = 1 << 20;
    std::size_t upstream_source_limit = 31;
    // Admit Orionet inputs beyond the static uint32 bound; main.cpp requires
    // every answer to be verified in this mode.
    bool upstream_runtime_verified = false;
};
void check_options(const Options& opt);

using HeapEntry = std::pair<Distance, Vertex>;
struct SequentialWorkspace {
    std::vector<Distance> distance[2];
    std::vector<Vertex> touched[2];
    std::vector<HeapEntry> heap[2];
};
SequentialWorkspace make_sequential_workspace(std::size_t n);
Result sequential_search(const Graph& g, Query q, SequentialWorkspace& ws,
                         bool bidirectional, std::uint64_t cap = 0);
Distance bfs_distance(const Graph& g, Query q);
struct BFSWorkspace {
    std::vector<Distance> distance;
    std::vector<Vertex> queue;
};
BFSWorkspace make_bfs_workspace(std::size_t n);
Result bfs_search(const Graph& g, Query q, BFSWorkspace& ws);

struct FrontierItem { std::size_t id; Distance distance; };
struct EdgeTask { std::size_t id, begin, end; };
struct alignas(64) ThreadBuffer {
    std::vector<FrontierItem> updates;
    std::vector<std::size_t> touched;
    Stats stats;
    double atomic_seconds = 0;
};
struct ParallelWorkspace {
    std::size_t size = 0;
    std::unique_ptr<std::atomic<Distance>[]> distance;
    std::unique_ptr<std::atomic<bool>[]> queued;
    std::vector<ThreadBuffer> local;
    std::vector<std::size_t> frontier, next;
    std::vector<std::size_t> touched;
    std::vector<EdgeTask> tasks;
};
ParallelWorkspace make_parallel_workspace(std::size_t n, int threads);
// ET/BiDS: Delta*-stepping with a shared threshold. balanced: C1, separate
// buckets and full bucket closure before advancing either certified radius.
Result parallel_search(const Graph& g, Query q, ParallelWorkspace& ws,
                       const Options& opt, bool bidirectional, bool balanced = false,
                       std::uint64_t cap = 0);

struct BatchResult {
    std::vector<Distance> distances;
    Stats stats;
    // Includes per-query reset, scheduling and scratch growth, excludes initial
    // workspace allocation, graph/query input, verification and output.
    double seconds = 0;
    bool used_avx2 = false;
    std::vector<RoundProfile> profile;
    std::size_t upstream_partitions = 0;
    bool upstream_static_range = true; // false: admitted by runtime verification
};
bool avx2_available();
BatchResult bit_batch_search(const Graph& g, const std::vector<Query>& queries,
                            const Options& opt, bool bidirectional);
BatchResult run_queries(const Graph& g, const std::vector<Query>& queries,
                        const std::string& algorithm, const Options& opt);
#ifdef PDC_WITH_ORIONET
BatchResult run_orionet_single(const Graph& g, const std::vector<Query>& queries,
                              const Options& opt, bool bidirectional);
BatchResult run_orionet_multi(const Graph& g, const std::vector<Query>& queries,
                             const Options& opt);
#endif
} // namespace pdc
