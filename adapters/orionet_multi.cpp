#include "ppsp.hpp"
#define PPSP OrionetMultiPPSP
#define Delta_Stepping OrionetMultiDelta
#define Rho_Stepping OrionetMultiRho
#define Bellman_Ford OrionetMultiBellmanFord
#define Algorithm OrionetMultiAlgorithm
#define rho_stepping orionet_multi_rho
#define delta_stepping orionet_multi_delta
#define bellman_ford orionet_multi_bellman_ford
#include "multi_ppsp.h"
#undef PPSP
#undef Delta_Stepping
#undef Rho_Stepping
#undef Bellman_Ford
#undef Algorithm
#undef rho_stepping
#undef delta_stepping
#undef bellman_ford
#include "orionet_common.hpp"
#include <cstdio>

namespace pdc {
namespace {
struct QueryPartition {
    parlay::sequence<std::pair<NodeId, NodeId>> pairs;
    std::vector<std::size_t> indices;
};
}
BatchResult run_orionet_multi(const pdc::Graph& g, const std::vector<Query>& queries,
                             const Options& opt) {
    BatchResult out;
    out.upstream_static_range = check_orionet_graph(g, opt);
    UpstreamOutputRedirect diagnostics;
    out.distances.assign(queries.size(), INF);
    std::vector<QueryPartition> partitions;
    parlay::execute_with_scheduler(opt.threads, [&] {
        auto original = make_orionet_graph(g);
        const auto partition_start = reference_now();
        // Original processing_set is uint32_t and uses signed `1 << sid`.
        // Limit sid to [0,30], never invoke undefined shifts, and report splitting.
        // This is a reference of partitioned original Multi-BiDS, not a claim
        // that upstream can run arbitrary-size source masks in one traversal.
        std::vector<NodeId> sources;
        std::size_t max_sources = 0;
        for (std::size_t i = 0; i < queries.size(); ++i) {
            auto q = queries[i];
            if (q.source == q.target) { out.distances[i] = 0; continue; }
            const auto absent = [&](NodeId v) { return std::find(sources.begin(), sources.end(), v) == sources.end(); };
            const auto extra = std::size_t(absent(q.source)) + std::size_t(absent(q.target));
            if (partitions.empty() || sources.size() + extra > opt.upstream_source_limit) {
                partitions.emplace_back(); sources.clear();
            }
            if (absent(q.source)) sources.push_back(q.source);
            if (absent(q.target)) sources.push_back(q.target);
            max_sources = std::max(max_sources, sources.size());
            partitions.back().pairs.emplace_back(q.source, q.target);
            partitions.back().indices.push_back(i);
        }
        out.upstream_partitions = partitions.size();
        const auto partition_seconds = reference_now() - partition_start;
        if (partitions.empty()) { out.seconds = partition_seconds; return; }
        auto execute = [&](auto& solver) {
            const auto start = reference_now();
            for (const auto& partition : partitions) {
                auto answers = solver.ppsp(partition.pairs);
                for (std::size_t j = 0; j < partition.indices.size(); ++j)
                    out.distances[partition.indices[j]] = original_distance(answers[j]);
            }
            out.seconds = reference_now() - start + partition_seconds;
        };
        // Upstream constructor prints max_sources. It stays visible on stderr
        // through the common CLI's output redirection (see main.cpp).
        if (opt.upstream_step == "delta") {
            OrionetMultiDelta solver(original, max_sources, static_cast<EdgeTy>(opt.delta)); execute(solver);
        } else if (opt.upstream_step == "rho") {
            OrionetMultiRho solver(original, max_sources, opt.upstream_rho); execute(solver);
        } else {
            OrionetMultiBellmanFord solver(original, max_sources); execute(solver);
        }
    });
    return out;
}
} // namespace pdc
