#include "ppsp.hpp"
#include <iostream>
#include <stdexcept>

int main() {
    try {
        std::vector<pdc::Edge> edges;
        for (pdc::Vertex v = 1; v < 80; ++v) { edges.push_back({v - 1, v, 1}); edges.push_back({0, v, 1}); }
        auto graph = pdc::make_graph(81, edges); // last vertex is disconnected
        std::vector<pdc::Query> queries;
        for (pdc::Vertex i = 0; i < 100; ++i) queries.push_back({i % 81, (i * 7 + 3) % 81});
        pdc::Options opt;
        auto expected = pdc::run_queries(graph, queries, "bfs", opt).distances;
        opt.threads = 4; opt.parallel_threshold = 0; opt.edge_grain = 2;
        opt.batch_kernel = "balanced"; opt.work_cap = 5; opt.profile = true;
        for (int repeat = 0; repeat < 3; ++repeat)
            for (const auto* algorithm : {"et", "bids", "balanced", "msbfs", "bitbfs", "inter", "adaptive"})
                if (pdc::run_queries(graph, queries, algorithm, opt).distances != expected)
                    throw std::runtime_error("Distance mismatch in race smoke test");
        std::cout << "PASS concurrent frontier, packed-mask, scheduler and profiling smoke tests\n";
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n'; return 1;
    }
}
