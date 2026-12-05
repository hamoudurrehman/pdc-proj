// Name isolation permits single- and multi-query upstream headers (which use
// identical global class names) in one executable. No algorithm is changed.
#include "ppsp.hpp"
#define PPSP OrionetSinglePPSP
#define Delta_Stepping OrionetSingleDelta
#define Rho_Stepping OrionetSingleRho
#define Bellman_Ford OrionetSingleBellmanFord
#define Algorithm OrionetSingleAlgorithm
#define rho_stepping orionet_single_rho
#define delta_stepping orionet_single_delta
#define bellman_ford orionet_single_bellman_ford
#include "ppsp.h"
#undef PPSP
#undef Delta_Stepping
#undef Rho_Stepping
#undef Bellman_Ford
#undef Algorithm
#undef rho_stepping
#undef delta_stepping
#undef bellman_ford
#include "orionet_common.hpp"

namespace pdc {
BatchResult run_orionet_single(const pdc::Graph& g, const std::vector<Query>& queries,
                              const Options& opt, bool bidirectional) {
    BatchResult out;
    out.upstream_static_range = check_orionet_graph(g, opt);
    out.distances.resize(queries.size());
    parlay::execute_with_scheduler(opt.threads, [&] {
        auto original = make_orionet_graph(g);
        auto execute = [&](auto& solver) {
            const auto start = reference_now();
            for (std::size_t i = 0; i < queries.size(); ++i) {
                auto q = queries[i];
                // Caller-owned reset is public upstream API. ppsp() itself has
                // reset commented out, so using its demo loop would leave stale
                // or uninitialized labels. Include reset in the timed interval.
                if (q.source == q.target) { out.distances[i] = 0; continue; }
                solver.reset();
                out.distances[i] = original_distance(solver.ppsp(q.source, q.target));
            }
            out.seconds = reference_now() - start;
        };
        if (opt.upstream_step == "delta") {
            OrionetSingleDelta solver(original, bidirectional, static_cast<EdgeTy>(opt.delta)); execute(solver);
        } else if (opt.upstream_step == "rho") {
            OrionetSingleRho solver(original, bidirectional, opt.upstream_rho); execute(solver);
        } else {
            OrionetSingleBellmanFord solver(original, bidirectional); execute(solver);
        }
    });
    return out;
}
} // namespace pdc
