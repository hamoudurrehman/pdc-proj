#pragma once
// Adapter designed by the team; OpenAI Codex assisted in the coding. The authors' kernels are
// included from the pinned, unmodified external/Orionet checkout.
// This header is included AFTER the upstream graph/search headers.
#include "ppsp.hpp"
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <stdexcept>

namespace pdc {
struct UpstreamOutputRedirect {
    int original_stdout = -1;
    UpstreamOutputRedirect() {
        std::fflush(stdout);
        original_stdout = dup(STDOUT_FILENO);
        if (original_stdout == -1 || dup2(STDERR_FILENO, STDOUT_FILENO) == -1)
            throw std::runtime_error("Cannot redirect Orionet diagnostics to stderr");
    }
    ~UpstreamOutputRedirect() {
        std::fflush(stdout);
        if (original_stdout != -1) { dup2(original_stdout, STDOUT_FILENO); close(original_stdout); }
    }
};
// Returns true when the static range bound holds. Otherwise the run is allowed
// only in runtime-verified mode (main.cpp then requires --verify or --expected).
inline bool check_orionet_graph(const pdc::Graph& g, const Options& opt) {
    if (opt.profile) throw std::runtime_error("Per-round profiling is not instrumented inside the original Orionet kernels");
    if (g.n < 2 || g.neighbor.size() < g.n)
        throw std::runtime_error("Original Orionet needs at least two vertices and arcs/vertices >= 1 (upstream density divisor)");
    const auto maximum = *std::max_element(g.weight.begin(), g.weight.end());
    // Original EdgeTy is uint32_t; it doubles distances when pruning and adds
    // tentative paths. Our independent implementation remains uint64_t.
    const std::uint64_t limit = std::uint64_t(DIST_MAX) - 1;
    // Static bound: a stored label is the length of a path of < n edges.
    const bool static_ok = maximum <= limit / (4 * std::uint64_t(g.n) + 4);
    if (!static_ok) {
        // No tighter static bound holds: upstream Delta*-stepping raises its
        // threshold by delta every round even when hop-limited rounds leave the
        // frontier behind, so labels on heavy non-shortest paths can exceed the
        // largest true distance. Paper-scale weights (2^18) on million-vertex
        // graphs are admitted only when every answer is checked against the
        // uint64 oracle; an overflow that changes an answer then fails the run.
        if (!opt.upstream_runtime_verified)
            throw std::runtime_error("Graph exceeds the static uint32 distance bound for original Orionet; "
                                     "use --upstream-range runtime-verified with --verify or --expected");
        if (maximum > limit / 16)
            throw std::runtime_error("Edge weights exceed the uint32 range of original Orionet");
    }
    if (g.n >= std::uint64_t(std::numeric_limits<NodeId>::max()) / opt.upstream_source_limit)
        throw std::runtime_error("Graph/source product exceeds Orionet's uint32 vertex-label space");
    if (opt.delta > DIST_MAX / 4) throw std::runtime_error("Delta exceeds original Orionet's uint32 threshold bound");
    return static_ok;
}

inline ::Graph make_orionet_graph(const pdc::Graph& g) {
    ::Graph original(true, true);
    original.n = g.n; original.m = g.neighbor.size();
    original.offset = parlay::sequence<EdgeId>(g.n + 1);
    original.edge = parlay::sequence<::Edge>(g.neighbor.size());
    parlay::parallel_for(0, g.n + 1, [&](std::size_t i) { original.offset[i] = g.offset[i]; });
    parlay::parallel_for(0, g.neighbor.size(), [&](std::size_t i) {
        original.edge[i] = ::Edge(g.neighbor[i], static_cast<EdgeTy>(g.weight[i]));
    });
    return original;
}
inline double reference_now() {
    return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
}
inline Distance original_distance(EdgeTy distance) { return distance == DIST_MAX ? INF : distance; }
} // namespace pdc
