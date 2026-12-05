#include "ppsp.hpp"
#include <algorithm>
#include <iostream>
#include <omp.h>
#include <random>
#include <stdexcept>

using namespace pdc;
namespace {
std::uint64_t checks = 0;
void require(bool condition, const std::string& message) {
    if (!condition) throw std::runtime_error(message);
}
// Structurally independent oracle: Floyd-Warshall, not another heap/frontier search.
std::vector<Distance> floyd(const Graph& g) {
    std::vector<Distance> d(g.n * g.n, INF);
    for (std::size_t u = 0; u < g.n; ++u) {
        d[u * g.n + u] = 0;
        for (auto e = g.offset[u]; e < g.offset[u + 1]; ++e) d[u * g.n + g.neighbor[e]] = g.weight[e];
    }
    for (std::size_t k = 0; k < g.n; ++k)
        for (std::size_t i = 0; i < g.n; ++i)
            for (std::size_t j = 0; j < g.n; ++j)
                d[i * g.n + j] = std::min(d[i * g.n + j], add_distance(d[i * g.n + k], d[k * g.n + j]));
    return d;
}
std::vector<Query> all_pairs(std::size_t n) {
    std::vector<Query> q;
    for (Vertex s = 0; s < n; ++s) for (Vertex t = 0; t < n; ++t) q.push_back({s, t});
    return q;
}
void validate(const Graph& g, const std::vector<Query>& q, Options opt,
              const std::vector<std::string>& algorithms) {
    auto expected = floyd(g);
    for (auto algorithm : algorithms) {
        auto result = run_queries(g, q, algorithm, opt);
        require(result.distances.size() == q.size(), "Output count mismatch");
        for (std::size_t i = 0; i < q.size(); ++i) {
            ++checks;
            auto want = expected[q[i].source * g.n + q[i].target];
            if (result.distances[i] != want)
                throw std::runtime_error(algorithm + " mismatch: " + std::to_string(q[i].source) + "->" +
                    std::to_string(q[i].target) + ", got=" + std::to_string(result.distances[i]) +
                    " expected=" + std::to_string(want) + " threads=" + std::to_string(opt.threads) +
                    " delta=" + std::to_string(opt.delta));
        }
    }
}
const std::vector<std::string> weighted = {"dijkstra", "bidijkstra", "et", "bids", "balanced", "serial", "inter", "intra", "adaptive"};
const std::vector<std::string> parallel_weighted = {"et", "bids", "balanced", "inter", "adaptive"};

void hand_and_boundaries() {
    Options opt;
    auto g = load_graph("data/hand.graph");
    auto q = load_queries("data/hand.queries", g.n);
    auto result = run_queries(g, q, "dijkstra", opt);
    require(result.distances == std::vector<Distance>({10, 12, INF, 0, 10, 10}), "Hand graph differs from expected distances");
    for (auto delta : {Distance(1), Distance(3), Distance(64), INF - 1}) {
        opt.delta = delta; opt.work_cap = 1;
        validate(g, all_pairs(g.n), opt, weighted);
    }
    validate(make_graph(1, {}), {{0, 0}}, opt, weighted);
    validate(make_graph(5, {}), all_pairs(5), opt, weighted);
    const Distance large = (INF - 1) / 3;
    auto huge = make_graph(4, {{0, 1, large}, {1, 2, large}, {2, 3, large}});
    for (auto delta : {Distance(1), Distance(11), INF - 1}) {
        opt.delta = delta;
        validate(huge, all_pairs(4), opt, weighted);
    }
    auto duplicates = make_graph(4, {{0, 1, 90}, {1, 0, 2}, {0, 1, 4}, {1, 1, 3}, {1, 2, 1}});
    require(duplicates.neighbor.size() == 4, "Duplicate normalization failed");
    validate(duplicates, all_pairs(4), opt, weighted);
    std::vector<Vertex> mapping;
    auto component = largest_component(duplicates, mapping);
    require(component.n == 3 && mapping[3] == std::numeric_limits<Vertex>::max(), "Component mapping failed");
    validate(component, all_pairs(3), opt, weighted);
    for (auto algorithm : weighted) require(run_queries(g, {}, algorithm, opt).distances.empty(), "Empty batch failed");
    bool rejected = false;
    try { run_queries(g, q, "bitbfs", opt); } catch (const std::exception&) { rejected = true; }
    require(rejected, "Weighted bit BFS was not rejected");
    auto ws = make_sequential_workspace(g.n);
    require(!sequential_search(g, {0, 6}, ws, true, 1).complete, "Work cap did not defer");
    require(sequential_search(g, {0, 6}, ws, true).distance == 12, "Workspace reset after cap failed");
    auto adaptive = run_queries(g, {{0, 6}, {0, 7}, {3, 3}}, "adaptive", opt);
    require(adaptive.stats.deferred_queries > 0, "Adaptive deferred phase was not exercised");
    opt.batch_kernel = "balanced"; opt.delta = 3;
    for (int threads : {1, 2, 4, 8}) {
        opt.threads = threads;
        validate(g, all_pairs(g.n), opt, {"inter", "intra", "adaptive"});
        auto combined = run_queries(g, {{0, 6}, {3, 3}}, "adaptive", opt);
        require(combined.stats.deferred_queries > 0, "C1+C3 deferred phase was not exercised");
    }
}

void randomized_weighted(bool quick) {
    std::mt19937 rng(20261205);
    for (int round = 0; round < (quick ? 12 : 80); ++round) {
        const std::size_t n = 2 + rng() % 29;
        std::vector<Edge> edges;
        for (Vertex u = 0; u < n; ++u) for (Vertex v = u + 1; v < n; ++v)
            if (rng() % 100 < unsigned(8 + round % 55)) edges.push_back({u, v, 1 + rng() % 1000});
        auto g = make_graph(n, edges);
        std::vector<Query> q;
        for (int i = 0; i < 48; ++i) q.push_back({static_cast<Vertex>(rng() % n), static_cast<Vertex>(rng() % n)});
        Options opt; opt.delta = Distance(1) << (round % 12); opt.work_cap = 5;
        validate(g, q, opt, weighted);
        if (round < (quick ? 3 : 12)) {
            q.resize(12);
            for (auto threads : {2, 4, 8}) {
                opt.threads = threads; opt.parallel_threshold = 0; opt.edge_grain = 2;
                opt.schedule = round % 3 == 0 ? "static" : round % 3 == 1 ? "guided" : "dynamic";
                for (int repeat = 0; repeat < (quick ? 1 : 3); ++repeat) validate(g, q, opt, parallel_weighted);
                opt.batch_kernel = "balanced";
                validate(g, q, opt, {"inter", "intra", "adaptive"});
                opt.batch_kernel = "bids";
            }
        }
    }
    // A long edge is discovered first; several cheaper relaxations within the
    // SAME bucket must reopen a vertex before C1 advances its settled radius.
    auto g = make_graph(8, {{0, 1, 9}, {0, 2, 1}, {2, 1, 1}, {1, 3, 1},
                           {3, 4, 1}, {4, 5, 1}, {5, 6, 1}, {6, 7, 1}, {0, 7, 40}});
    Options opt; opt.delta = 16; opt.parallel_threshold = 0; opt.edge_grain = 1; opt.threads = 4;
    validate(g, all_pairs(8), opt, parallel_weighted);
}

void bit_batches(bool quick) {
    Options opt;
    // Exhaust every labeled simple undirected graph on five vertices (four in
    // quick mode). Includes disconnected graphs and all odd/even path lengths.
    const Vertex n = quick ? 4 : 5;
    const unsigned pairs = n * (n - 1) / 2;
    for (unsigned mask = 0; mask < (1u << pairs); ++mask) {
        unsigned bit = 0;
        std::vector<Edge> edges;
        for (Vertex u = 0; u < n; ++u) for (Vertex v = u + 1; v < n; ++v, ++bit)
            if (mask & (1u << bit)) edges.push_back({u, v, 1});
        auto g = make_graph(n, edges);
        opt.simd = false; validate(g, all_pairs(n), opt, {"msbfs", "bitbfs"});
        opt.simd = true; validate(g, all_pairs(n), opt, {"msbfs", "bitbfs"});
    }
    for (Vertex size : {Vertex(3), Vertex(8), Vertex(33), Vertex(67)}) {
        std::vector<Edge> edges;
        for (Vertex u = 1; u + 1 < size; ++u) edges.push_back({u - 1, u, 1}); // last vertex isolated
        if (size > 8) for (Vertex u = 2; u < size / 2; ++u) edges.push_back({0, u, 1}); // asymmetric hub
        auto g = make_graph(size, edges);
        std::vector<Query> q;
        for (std::size_t i = 0; i < 257; ++i) q.push_back({static_cast<Vertex>(i % size), static_cast<Vertex>((i * 7 + 3) % size)});
        for (auto count : {1, 31, 32, 33, 63, 64, 65, 257}) {
            auto part = std::vector<Query>(q.begin(), q.begin() + count);
            for (auto threads : {1, 2, 4, 8}) {
                opt.threads = threads; opt.parallel_threshold = 0;
                opt.simd = false; validate(g, part, opt, {"msbfs", "bitbfs"});
                opt.simd = true; validate(g, part, opt, {"msbfs", "bitbfs"});
            }
        }
    }
    auto trivial = make_graph(1, {});
    validate(trivial, std::vector<Query>(65, {0, 0}), opt, {"msbfs", "bitbfs"});
}

void large_frontiers() {
    // Two hubs joined by a bridge: tests edge splitting and SIMD's multi-block
    // OpenMP branch, with an odd three-edge path between opposite leaves.
    const Vertex n = 4101, other_hub = 2051;
    std::vector<Edge> edges = {{0, other_hub, 1}};
    for (Vertex v = 1; v < n; ++v)
        if (v != other_hub) edges.push_back({v < other_hub ? 0 : other_hub, v, 1});
    auto g = make_graph(n, edges);
    std::vector<Query> q;
    for (Vertex i = 0; i < 65; ++i) q.push_back({i, n - 1 - i});
    std::vector<Distance> expected;
    for (auto query : q) expected.push_back(bfs_distance(g, query));
    Options opt; opt.threads = 4; opt.parallel_threshold = 0; opt.edge_grain = 64; opt.work_cap = 1;
    auto algorithms = weighted;
    algorithms.push_back("msbfs"); algorithms.push_back("bitbfs");
    for (auto algorithm : algorithms) {
        auto out = run_queries(g, q, algorithm, opt);
        require(out.distances == expected, "Large frontier mismatch: " + algorithm);
        checks += q.size();
    }
    opt.simd = false;
    require(run_queries(g, q, "bitbfs", opt).distances == expected, "Large scalar bit frontier mismatch");
    checks += q.size();
}
} // namespace

int main(int argc, char** argv) {
    try {
        const bool quick = argc > 1 && std::string(argv[1]) == "--quick";
        omp_set_dynamic(0);
        hand_and_boundaries(); std::cout << "PASS hand graphs, arithmetic, caps and input invariants\n" << std::flush;
        randomized_weighted(quick); std::cout << "PASS weighted Floyd-Warshall comparisons and 1/2/4/8-thread stress\n" << std::flush;
        bit_batches(quick); std::cout << "PASS exhaustive unit graphs, SIMD tails and batch boundaries\n";
        large_frontiers(); std::cout << "PASS high-degree splitting and parallel SIMD blocks\n";
        std::cout << "PASS " << checks << " independently checked distances; AVX2=" << avx2_available() << '\n';
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "FAIL: " << error.what() << '\n'; return 1;
    }
}
