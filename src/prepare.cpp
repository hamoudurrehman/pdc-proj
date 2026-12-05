#include "ppsp.hpp"
#include <algorithm>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <random>
#include <stdexcept>

namespace pdc {
namespace {
std::uint64_t integer(const std::string& s) {
    if (s.empty() || s.find_first_not_of("0123456789") != std::string::npos)
        throw std::runtime_error("Expected a nonnegative integer: " + s);
    return std::stoull(s);
}
std::ofstream output(const std::filesystem::path& path) {
    std::ofstream out(path);
    if (!out) throw std::runtime_error("Cannot write: " + path.string());
    out.exceptions(std::ios::badbit | std::ios::failbit);
    return out;
}
}

int prepare_main(int argc, char** argv) {
    std::string input, format = "edge", directory;
    std::uint64_t seed = 20261205, pairs = 20, random_count = 1000;
    Distance maximum_weight = 0;
    bool unit = false;
    for (int i = 1; i < argc; ++i) {
        std::string key = argv[i];
        if (key == "--help") {
            std::cout << "Usage: ppsp prepare --graph FILE --output DIR [options]\n"
                "  --format edge|dimacs|snap  Input format; all graphs are undirected\n"
                "  --unit                     Replace weights with 1 (hop-distance queries)\n"
                "  --random-weights MAX       Assign uniform [1,MAX] weights after deduplication\n"
                "  --seed N                   Default 20261205\n"
                "  --pairs N                  Queries per percentile, default 20\n"
                "  --random-queries N         Uniform validation queries, default 1000\n"
                "Extracts the largest connected component and writes its ID mapping, graph,\n"
                "p01/p50/p99 query files, exact distance/rank labels, random.queries, and\n"
                "mixed batch32/batch64/batch256 files. Percentiles use nearest rank among\n"
                "reachable vertices OTHER than the source; ties break by vertex ID.\n"
                "Each batch cycles/shuffles the labeled query pool, so duplicates are possible.\n"
                "SNAP input is uncompressed, headerless u v pairs with # comments.\n";
            return 0;
        }
        if (key == "--unit") { unit = true; continue; }
        if (i + 1 == argc) throw std::runtime_error("Missing value for " + key);
        const std::string value = argv[++i];
        if (key == "--graph") input = value;
        else if (key == "--format") format = value;
        else if (key == "--output") directory = value;
        else if (key == "--seed") seed = integer(value);
        else if (key == "--pairs") pairs = integer(value);
        else if (key == "--random-queries") random_count = integer(value);
        else if (key == "--random-weights") {
            maximum_weight = integer(value);
            if (!maximum_weight) throw std::runtime_error("Random weight maximum must be positive");
        } else throw std::runtime_error("Unknown preparation option: " + key);
    }
    if (input.empty() || directory.empty()) throw std::runtime_error("prepare requires --graph and --output");
    if (pairs == 0 || pairs > 1000000 || random_count == 0 || random_count > 10000000)
        throw std::runtime_error("Invalid preparation query count");
    if (unit && maximum_weight) throw std::runtime_error("Choose --unit OR --random-weights");
    auto graph = load_graph(input, format, unit);
    const auto original_vertices = graph.n;
    std::vector<Vertex> mapping;
    graph = largest_component(graph, mapping);
    if (graph.n < 2) throw std::runtime_error("Percentile queries require a component with at least two vertices");
    if (maximum_weight) randomize_weights(graph, maximum_weight, seed);
    const std::filesystem::path dir(directory);
    std::filesystem::create_directories(dir);
    save_graph(graph, (dir / "graph.txt").string());
    {
        auto out = output(dir / "vertex-map.csv");
        out << "original_id,component_id\n";
        // original_id is the ID as written in the input file: DIMACS is one-based.
        const std::size_t first_id = format == "dimacs" ? 1 : 0;
        for (std::size_t v = 0; v < mapping.size(); ++v) {
            out << v + first_id << ',';
            if (mapping[v] == std::numeric_limits<Vertex>::max()) out << -1; else out << mapping[v];
            out << '\n';
        }
    }
    // Separate stream from randomize_weights(seed): reusing the same seed would
    // make each sampled endpoint a function of an assigned edge weight.
    std::mt19937_64 rng(seed ^ 0x9E3779B97F4A7C15ULL);
    std::uniform_int_distribution<Vertex> vertex(0, static_cast<Vertex>(graph.n - 1));
    const int percentiles[] = {1, 50, 99};
    const char* names[] = {"p01.queries", "p50.queries", "p99.queries"};
    std::vector<Query> groups[3], pool;
    auto labels = output(dir / "percentiles.csv");
    labels << "percentile,source,target,distance,rank,reachable_targets\n";
    for (std::uint64_t sample = 0; sample < pairs; ++sample) {
        auto source = vertex(rng);
        auto dist = reference_distances(graph, source);
        std::vector<HeapEntry> targets;
        targets.reserve(graph.n - 1);
        for (std::size_t v = 0; v < graph.n; ++v)
            if (v != source && dist[v] != INF) targets.emplace_back(dist[v], static_cast<Vertex>(v));
        for (int i = 0; i < 3; ++i) {
            const auto rank = (std::uint64_t(percentiles[i]) * targets.size() + 99) / 100; // 1-based
            std::nth_element(targets.begin(), targets.begin() + rank - 1, targets.end());
            auto [distance, target] = targets[rank - 1];
            groups[i].push_back({source, target}); pool.push_back({source, target});
            labels << percentiles[i] << ',' << source << ',' << target << ',' << distance
                   << ',' << rank << ',' << targets.size() << '\n';
        }
    }
    for (int i = 0; i < 3; ++i) {
        auto out = output(dir / names[i]);
        for (auto q : groups[i]) out << q.source << ' ' << q.target << '\n';
    }
    {
        auto out = output(dir / "random.queries");
        for (std::uint64_t i = 0; i < random_count; ++i) out << vertex(rng) << ' ' << vertex(rng) << '\n';
    }
    for (auto size : {32, 64, 256}) {
        auto out = output(dir / ("batch" + std::to_string(size) + ".queries"));
        std::shuffle(pool.begin(), pool.end(), rng);
        for (int i = 0; i < size; ++i) {
            auto q = pool[std::size_t(i) % pool.size()];
            out << q.source << ' ' << q.target << '\n';
        }
    }
    auto manifest = output(dir / "manifest.json");
    manifest << "{\"schema\":1,\"seed\":" << seed << ",\"input_format\":\"" << format
             << "\",\"original_vertices\":" << original_vertices << ",\"vertices\":" << graph.n
             << ",\"undirected_edges\":" << graph.neighbor.size() / 2
             << ",\"unit_weight\":" << (graph.unit_weight ? "true" : "false")
             << ",\"random_weight_max\":" << maximum_weight << ",\"pairs_per_percentile\":" << pairs
             << ",\"validation_queries\":" << random_count
             << ",\"percentile_method\":\"exact source-distance nearest rank; exclude source; ties by ID\"}\n";
    std::cout << "Prepared " << graph.n << " vertices, " << graph.neighbor.size() / 2
              << " undirected edges, " << pairs << " queries per percentile and " << random_count
              << " validation queries in " << directory << '\n';
    return 0;
}
} // namespace pdc
