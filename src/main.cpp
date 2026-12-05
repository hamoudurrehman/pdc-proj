#include "ppsp.hpp"
#include <algorithm>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <omp.h>
#include <stdexcept>

namespace {
const char* help = R"HELP(Parallel PPSP: one CSR graph and one interface for all algorithms.

Build: make                 Test: make test
Run:   ./build/ppsp --graph data/hand.graph --source 0 --target 5 --algorithm bids --threads 4 --verify
Batch: ./build/ppsp --graph data/hand.graph --queries data/hand.queries --algorithm adaptive --threads 4 --verify

Required: --graph FILE and either --queries FILE or --source S --target T
  --algorithm NAME    dijkstra, bidijkstra, bfs, et, bids (default), balanced,
                      serial, inter, intra, adaptive, msbfs, bitbfs
                      orionet-et, orionet-bids, orionet-multi (make orionet)
  --threads N         OpenMP worker limit (default: available processors)
  --delta N           Weighted stepping width (default: 64)
  --threshold N       Minimum edge work to use a parallel frontier (default: 2048)
  --work-cap N        C3 sequential edge budget before deferral; 0 disables cap
  --edge-grain N      Maximum edges per weighted task (default: 1024)
  --schedule NAME     Across-query static/dynamic/guided (default: dynamic)
  --batch-kernel NAME  bids (default), or balanced to combine C1 with C3/inter/intra
  --upstream-step NAME Original Orionet delta (default), rho, bellman-ford
  --upstream-rho N     Original rho-stepping rank parameter (default: 1048576)
  --upstream-source-limit N  Multi-BiDS partition limit, 2..31 (default: 31)
  --upstream-range MODE static (default) refuses inputs whose labels could
                      overflow Orionet's uint32 distances; runtime-verified
                      admits them but requires --verify or --expected, so any
                      overflow that changes an answer fails the run
  --simd MODE         auto (runtime AVX2 if supported), scalar, avx2 (required)
  --format NAME       edge (default), dimacs or snap (unweighted u v pairs)
  --unit              Explicitly replace weights with 1; computes hop distances
  --warmup N          Untimed warm-up batches (default: 1)
  --repeat N          Timed batches (default: 5); reports median
  --verify            Compare to Dijkstra (BFS for bfs/msbfs/bitbfs), outside timing
  --expected FILE     Compare to distances in FILE instead (one per line, INF for
                      unreachable), e.g. saved from an earlier --verify run
  --json              JSON results, raw times, median, counters and configuration
  --profile FILE      Diagnostic per-round CSV; additional timers perturb runtime
                      Atomic times sum worker durations, NOT wall-time fractions

Prepare datasets: ./build/ppsp prepare --help

Graph: N M, then M lines 'u v positive_weight', zero-based vertices. '#' comments.
DIMACS: 'p sp N M', then M 'a u v weight' lines with one-based IDs.
ALL inputs become UNDIRECTED CSR; duplicate edges keep their minimum weight.
Queries always use zero-based IDs, one 'source target' per line, no header.
Unreachable output: INF (JSON: null). bitbfs/msbfs require unit weights.

et/bids: paper's early termination / bidirectional Delta*-stepping.
balanced: C1, edge-volume direction selection with fully closed buckets.
bitbfs: C2, 32 bidirectional unit-weight queries/word; msbfs: 64 one-way queries.
serial/inter/intra: fixed batch policies; adaptive: C3, capped inter-query work
followed by intra-query reruns. Results remain in original query order.
The bids batch policy uses sequential bidirectional Dijkstra across queries;
balanced uses C1 both across and inside queries. Its work cap is checked at
round boundaries, so a single round may exceed the requested edge budget.

Timing includes reset, scheduling and scratch growth; initial workspace allocation,
graph loading, verification and printing are excluded. Batch allocation can be
O(threads * vertices). Timings are measured locally; no speedup is guaranteed.
References: arxiv.org/abs/2506.16488, github.com/ucrparlay/Orionet.
Independent implementation with AI assistance (OpenAI Codex, Claude Code); see source comments.
Original Orionet modes use ParlayLib and uint32 distances (guarded range).
Single-query mode calls its public reset() before each nontrivial query.
Multi-BiDS partitions batches at <=31 distinct endpoints because upstream's
source-processing mask is uint32. The partition count is reported in JSON.
The original kernels remain unchanged; adapters handle I/O and identity queries.
)HELP";

std::uint64_t integer(const std::string& s) {
    if (s.empty() || s.find_first_not_of("0123456789") != std::string::npos)
        throw std::runtime_error("Expected a nonnegative integer: " + s);
    return std::stoull(s);
}
void distance_json(pdc::Distance d) {
    if (d == pdc::INF) std::cout << "null"; else std::cout << d;
}
} // namespace

int main(int argc, char** argv) {
    try {
        if (argc > 1 && std::string(argv[1]) == "prepare") return pdc::prepare_main(argc - 1, argv + 1);
        pdc::Options opt;
        opt.threads = omp_get_num_procs();
        std::string graph_path, query_path, algorithm = "bids", format = "edge", profile_path, expected_path;
        std::uint64_t source = 0, target = 0;
        bool has_source = false, has_target = false, unit = false, verify = false, json = false;
        int repeat = 5, warmup = 1;
        for (int i = 1; i < argc; ++i) {
            std::string key = argv[i];
            if (key == "--help" || key == "-h") { std::cout << help; return 0; }
            if (key == "--verify") { verify = true; continue; }
            if (key == "--unit") { unit = true; continue; }
            if (key == "--json") { json = true; continue; }
            if (i + 1 == argc) throw std::runtime_error("Missing value for " + key);
            const std::string value = argv[++i];
            if (key == "--graph") graph_path = value;
            else if (key == "--queries") query_path = value;
            else if (key == "--expected") expected_path = value;
            else if (key == "--algorithm") algorithm = value;
            else if (key == "--format") format = value;
            else if (key == "--source") { source = integer(value); has_source = true; }
            else if (key == "--target") { target = integer(value); has_target = true; }
            else if (key == "--threads") {
                auto v = integer(value);
                if (v < 1 || v > 1024) throw std::runtime_error("Threads must be in [1, 1024]");
                opt.threads = static_cast<int>(v);
            } else if (key == "--delta") opt.delta = integer(value);
            else if (key == "--threshold") opt.parallel_threshold = integer(value);
            else if (key == "--work-cap") opt.work_cap = integer(value);
            else if (key == "--edge-grain") opt.edge_grain = integer(value);
            else if (key == "--schedule") opt.schedule = value;
            else if (key == "--batch-kernel") opt.batch_kernel = value;
            else if (key == "--upstream-step") opt.upstream_step = value;
            else if (key == "--upstream-rho") opt.upstream_rho = integer(value);
            else if (key == "--upstream-source-limit") opt.upstream_source_limit = integer(value);
            else if (key == "--upstream-range") {
                if (value != "static" && value != "runtime-verified") throw std::runtime_error("Invalid --upstream-range");
                opt.upstream_runtime_verified = value == "runtime-verified";
            }
            else if (key == "--profile") { profile_path = value; opt.profile = true; }
            else if (key == "--repeat" || key == "--warmup") {
                auto v = integer(value);
                if (v > 10000 || (key == "--repeat" && v == 0)) throw std::runtime_error("Invalid repetition count");
                if (key == "--repeat") repeat = static_cast<int>(v); else warmup = static_cast<int>(v);
            } else if (key == "--simd") {
                if (value != "scalar" && value != "auto" && value != "avx2") throw std::runtime_error("Invalid SIMD mode");
                if (value == "avx2" && !pdc::avx2_available()) throw std::runtime_error("AVX2 is unavailable on this CPU");
                opt.simd = value != "scalar";
            } else throw std::runtime_error("Unknown option: " + key);
        }
        if (graph_path.empty()) throw std::runtime_error("--graph is required; use --help");
        if ((!query_path.empty() && (has_source || has_target)) ||
            (query_path.empty() && !(has_source && has_target)))
            throw std::runtime_error("Provide --queries OR both --source and --target");
        pdc::check_options(opt);
        omp_set_dynamic(0);
        auto graph = pdc::load_graph(graph_path, format, unit);
        std::vector<pdc::Query> queries;
        if (!query_path.empty()) queries = pdc::load_queries(query_path, graph.n);
        else {
            if (source >= graph.n || target >= graph.n) throw std::runtime_error("Query vertex out of range");
            queries.push_back({static_cast<pdc::Vertex>(source), static_cast<pdc::Vertex>(target)});
        }
        std::vector<pdc::Distance> expected;
        const bool bfs_oracle = algorithm == "bfs" || algorithm == "msbfs" || algorithm == "bitbfs";
        const bool expected_file = !expected_path.empty();
        if (expected_file) {
            // Saved oracle output: lets a benchmark sweep check every run of every
            // configuration without recomputing Dijkstra for each one.
            std::ifstream in(expected_path);
            if (!in) throw std::runtime_error("Cannot read expected distances: " + expected_path);
            std::string token;
            while (in >> token) expected.push_back(token == "INF" ? pdc::INF : integer(token));
            if (expected.size() != queries.size())
                throw std::runtime_error("Expected-distance file has " + std::to_string(expected.size()) +
                                         " values for " + std::to_string(queries.size()) + " queries");
            verify = true;
        } else if (verify) {
            if (bfs_oracle) {
                auto ws = pdc::make_bfs_workspace(graph.n);
                for (auto q : queries) expected.push_back(pdc::bfs_search(graph, q, ws).distance);
            } else {
                auto ws = pdc::make_sequential_workspace(graph.n);
                for (auto q : queries) expected.push_back(pdc::sequential_search(graph, q, ws, false).distance);
            }
        }
        if (opt.upstream_runtime_verified && !verify)
            throw std::runtime_error("--upstream-range runtime-verified requires --verify or --expected");
        std::ofstream profile;
        if (opt.profile) {
            profile.open(profile_path);
            if (!profile) throw std::runtime_error("Cannot write profile: " + profile_path);
            profile.exceptions(std::ios::failbit | std::ios::badbit);
            profile << "run,query_index,query_count,attempt,round,side,frontier_vertices,frontier_edges,parallel,relaxation_seconds,merge_seconds,atomic_worker_seconds\n";
            profile << std::setprecision(12);
        }
        std::vector<double> samples;
        std::vector<pdc::Stats> counters;
        pdc::BatchResult result;
        for (int run = -warmup; run < repeat; ++run) {
            auto run_options = opt;
            run_options.profile = opt.profile && run >= 0;
            result = pdc::run_queries(graph, queries, algorithm, run_options);
            if (verify && result.distances != expected) {
                std::size_t i = 0;
                while (i < expected.size() && expected[i] == result.distances[i]) ++i;
                throw std::runtime_error("Correctness mismatch at query " + std::to_string(i));
            }
            if (run >= 0) {
                samples.push_back(result.seconds); counters.push_back(result.stats);
                if (opt.profile) for (const auto& r : result.profile)
                    profile << run << ',' << r.query_index << ',' << r.query_count << ',' << r.attempt << ','
                            << r.round << ',' << r.side << ',' << r.frontier_vertices << ',' << r.frontier_edges << ','
                            << r.parallel << ',' << r.relaxation_seconds << ',' << r.merge_seconds << ',' << r.atomic_worker_seconds << '\n';
            }
        }
        auto sorted = samples; std::sort(sorted.begin(), sorted.end());
        const double median = sorted.size() % 2 ? sorted[sorted.size() / 2]
            : (sorted[sorted.size() / 2 - 1] + sorted[sorted.size() / 2]) / 2;
        std::cout << std::setprecision(12);
        if (json) {
            const bool upstream = algorithm.rfind("orionet-", 0) == 0;
            std::cout << "{\"algorithm\":\"" << algorithm << "\",\"vertices\":" << graph.n
                      << ",\"arcs\":" << graph.neighbor.size() << ",\"queries\":" << queries.size()
                      << ",\"threads\":" << opt.threads << ",\"delta\":" << opt.delta
                      << ",\"threshold\":" << opt.parallel_threshold << ",\"work_cap\":" << opt.work_cap
                      << ",\"edge_grain\":" << opt.edge_grain << ",\"batch_kernel\":\"" << opt.batch_kernel
                      << "\",\"schedule\":\"" << opt.schedule
                      << "\",\"unit_weight\":" << (graph.unit_weight ? "true" : "false")
                      << ",\"verified\":" << (verify ? "true" : "false")
                      << ",\"verification_oracle\":\"" << (expected_file ? "expected-file" : bfs_oracle ? "bfs" : "dijkstra") << '"'
                      << ",\"profiled\":" << (opt.profile ? "true" : "false")
                      << ",\"compiler\":" << std::quoted(__VERSION__) << ",\"openmp\":" << _OPENMP
                      << ",\"implementation\":\"" << (upstream ? "original-orionet-with-adapter" : "independent-openmp") << '"'
                      << ",\"work_counters_available\":" << (upstream ? "false" : "true")
                      << ",\"distance_bits\":" << (upstream ? 32 : 64)
                      << ",\"upstream_step\":" << std::quoted(opt.upstream_step)
                      << ",\"upstream_rho\":" << opt.upstream_rho
                      << ",\"upstream_source_limit\":" << opt.upstream_source_limit
                      << ",\"upstream_partitions\":" << result.upstream_partitions
                      << ",\"upstream_range_guard\":\"" << (!upstream ? "none" : result.upstream_static_range ? "static" : "runtime-verified") << '"'
#ifdef PDC_WITH_ORIONET
                      << ",\"orionet_commit\":" << std::quoted(PDC_ORIONET_COMMIT)
#endif
                      << ",\"avx2\":" << (result.used_avx2 ? "true" : "false")
                      << ",\"median_seconds\":" << median << ",\"seconds\":[";
            for (std::size_t i = 0; i < samples.size(); ++i) { if (i) std::cout << ','; std::cout << samples[i]; }
            std::cout << "],\"stats\":[";
            for (std::size_t i = 0; i < counters.size(); ++i) {
                if (i) std::cout << ',';
                auto s = counters[i];
                std::cout << "{\"edges_scanned\":" << s.edges_scanned << ",\"vertices_expanded\":" << s.vertices_expanded
                          << ",\"rounds\":" << s.rounds << ",\"parallel_rounds\":" << s.parallel_rounds
                          << ",\"deferred_queries\":" << s.deferred_queries << '}';
            }
            std::cout << "],\"distances\":[";
            for (std::size_t i = 0; i < result.distances.size(); ++i) { if (i) std::cout << ','; distance_json(result.distances[i]); }
            std::cout << "]}\n";
        } else {
            std::cout << "source,target,distance\n";
            for (std::size_t i = 0; i < queries.size(); ++i) {
                std::cout << queries[i].source << ',' << queries[i].target << ',';
                if (result.distances[i] == pdc::INF) std::cout << "INF"; else std::cout << result.distances[i];
                std::cout << '\n';
            }
            std::cerr << std::setprecision(8) << algorithm << ": median " << median << " s for " << queries.size()
                      << " queries; " << repeat << " runs; " << (verify ? "verified" : "verification not requested") << '\n';
        }
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "error: " << error.what() << '\n'; return 1;
    }
}
