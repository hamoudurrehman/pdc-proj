#include "ppsp.hpp"
#include <algorithm>
#include <omp.h>
#include <stdexcept>
#if defined(__x86_64__) || defined(__i386__)
#include <immintrin.h>
#endif

namespace pdc {
bool avx2_available() {
#if defined(__x86_64__) || defined(__i386__)
    return __builtin_cpu_supports("avx2");
#else
    return false;
#endif
}
namespace {
// Keep the explicit scalar comparison scalar even under -O3/-march=native.
// Other loops may still be optimized normally by the compiler.
#if defined(__GNUC__) && !defined(__clang__)
__attribute__((optimize("no-tree-vectorize")))
#endif
std::uint64_t commit_scalar(std::uint64_t* seen, std::uint64_t* current,
                            std::uint64_t* next, std::size_t begin, std::size_t end,
                            std::uint64_t selected, std::uint64_t active) {
    std::uint64_t meetings = 0;
#if defined(__clang__)
    #pragma clang loop vectorize(disable) interleave(disable)
#endif
    for (std::size_t u = begin; u < end; ++u) {
        auto fresh = next[u] & ~seen[u] & selected;
        seen[u] |= fresh;
        current[u] = ((current[u] & ~selected) | fresh) & active;
        next[u] = 0;
        meetings |= seen[u] & (seen[u] >> 32);
    }
    return meetings & 0xffffffffULL;
}
#if defined(__x86_64__) || defined(__i386__)
// Runtime dispatch keeps the normal binary portable. Four vertex masks per
// instruction; unaligned loads avoid imposing alignment on std::vector storage.
__attribute__((target("avx2")))
std::uint64_t commit_avx2(std::uint64_t* seen, std::uint64_t* current,
                          std::uint64_t* next, std::size_t begin, std::size_t end,
                          std::uint64_t selected, std::uint64_t active) {
    auto select = _mm256_set1_epi64x(static_cast<long long>(selected));
    auto live = _mm256_set1_epi64x(static_cast<long long>(active));
    auto meetings = _mm256_setzero_si256();
    std::size_t u = begin;
    for (; end - u >= 4; u += 4) {
        auto old = _mm256_loadu_si256(reinterpret_cast<const __m256i*>(seen + u));
        auto incoming = _mm256_loadu_si256(reinterpret_cast<const __m256i*>(next + u));
        auto fresh = _mm256_and_si256(_mm256_andnot_si256(old, incoming), select);
        auto visited = _mm256_or_si256(old, fresh);
        auto previous = _mm256_loadu_si256(reinterpret_cast<const __m256i*>(current + u));
        auto frontier = _mm256_and_si256(_mm256_or_si256(_mm256_andnot_si256(select, previous), fresh), live);
        _mm256_storeu_si256(reinterpret_cast<__m256i*>(seen + u), visited);
        _mm256_storeu_si256(reinterpret_cast<__m256i*>(current + u), frontier);
        _mm256_storeu_si256(reinterpret_cast<__m256i*>(next + u), _mm256_setzero_si256());
        meetings = _mm256_or_si256(meetings, _mm256_and_si256(visited, _mm256_srli_epi64(visited, 32)));
    }
    alignas(32) std::uint64_t lanes[4];
    _mm256_store_si256(reinterpret_cast<__m256i*>(lanes), meetings);
    return ((lanes[0] | lanes[1] | lanes[2] | lanes[3]) & 0xffffffffULL)
        | commit_scalar(seen, current, next, u, end, selected, active);
}
#endif
} // namespace

BatchResult bit_batch_search(const Graph& g, const std::vector<Query>& queries,
                            const Options& opt, bool bidirectional) {
    check_options(opt);
    if (!g.unit_weight) throw std::runtime_error("bitbfs/msbfs require unit weights; use --unit explicitly for hop distances");
    for (auto q : queries) check_query(g, q);
    BatchResult out;
    out.distances.assign(queries.size(), INF);
    out.used_avx2 = opt.simd && avx2_available();
    std::vector<std::uint64_t> seen(g.n), current(g.n), next(g.n);
    std::vector<Vertex> frontier;
    std::vector<double> atomic_times(opt.threads, 0);
    frontier.reserve(g.n);
    auto commit = commit_scalar;
#if defined(__x86_64__) || defined(__i386__)
    if (out.used_avx2) commit = commit_avx2;
#endif
    const double start = omp_get_wtime();
    const std::size_t capacity = bidirectional ? 32 : 64;
    for (std::size_t base = 0; base < queries.size(); base += capacity) {
        const auto count = std::min(capacity, queries.size() - base);
        std::fill(seen.begin(), seen.end(), 0);
        std::fill(current.begin(), current.end(), 0);
        std::fill(next.begin(), next.end(), 0);
        std::uint64_t active = count == 64 ? ~std::uint64_t(0) : (std::uint64_t(1) << count) - 1;
        for (std::size_t i = 0; i < count; ++i) {
            auto q = queries[base + i];
            auto bit = std::uint64_t(1) << i;
            if (q.source == q.target) { out.distances[base + i] = 0; active &= ~bit; continue; }
            seen[q.source] |= bit; current[q.source] |= bit;
            if (bidirectional) { seen[q.target] |= bit << 32; current[q.target] |= bit << 32; }
        }
        Distance level[2] = {0, 0};
        while (active) {
            const auto active_word = bidirectional ? active | (active << 32) : active;
            std::uint64_t volume[2] = {0, 0};
            std::uint64_t live[2] = {0, 0};
            for (std::size_t u = 0; u < g.n; ++u) {
                current[u] &= active_word;
                auto forward = bidirectional ? current[u] & 0xffffffffULL : current[u];
                auto backward = bidirectional ? current[u] >> 32 : 0;
                live[0] |= forward; live[1] |= backward;
                if (forward) volume[0] += g.offset[u + 1] - g.offset[u];
                if (backward) volume[1] += g.offset[u + 1] - g.offset[u];
            }
            // An exhausted direction without a meeting proves disconnection.
            active &= bidirectional ? live[0] & live[1] : live[0];
            if (!active) break;
            const int side = bidirectional && volume[1] < volume[0] ? 1 : 0;
            const auto selected = side ? active << 32 : active;
            const auto still_active = bidirectional ? active | (active << 32) : active;
            frontier.clear();
            for (std::size_t u = 0; u < g.n; ++u)
                if (current[u] & selected) frontier.push_back(static_cast<Vertex>(u));
            const bool parallel = opt.threads > 1 && volume[side] >= opt.parallel_threshold;
            std::uint64_t scans = 0;
            const double propagation_start = opt.profile ? omp_get_wtime() : 0;
            if (opt.profile) std::fill(atomic_times.begin(), atomic_times.end(), 0);
            auto propagate = [&](std::size_t j) {
                auto u = frontier[j];
                const auto bits = current[u] & selected;
                for (auto e = g.offset[u]; e < g.offset[u + 1]; ++e) {
                    auto v = g.neighbor[e];
                    auto fresh = bits & ~seen[v];
                    // seen/current are immutable during propagation; only next
                    // has concurrent writers. The implicit barrier precedes SIMD.
                    if (fresh) {
                        if (parallel) {
                            const double atomic_start = opt.profile ? omp_get_wtime() : 0;
                            __atomic_fetch_or(&next[v], fresh, __ATOMIC_RELAXED);
                            if (opt.profile) atomic_times[omp_get_thread_num()] += omp_get_wtime() - atomic_start;
                        }
                        else next[v] |= fresh;
                    }
                }
                return g.offset[u + 1] - g.offset[u];
            };
            if (parallel) {
                #pragma omp parallel for num_threads(opt.threads) schedule(dynamic, 8) reduction(+:scans)
                for (std::size_t j = 0; j < frontier.size(); ++j) scans += propagate(j);
            } else {
                for (std::size_t j = 0; j < frontier.size(); ++j) scans += propagate(j);
            }
            out.stats.edges_scanned += scans;
            out.stats.vertices_expanded += frontier.size();
            ++out.stats.rounds;
            if (parallel) ++out.stats.parallel_rounds;
            std::uint64_t meetings = 0;
            const double merge_start = opt.profile ? omp_get_wtime() : 0;
            constexpr std::size_t block = 2048;
            const auto blocks = (g.n + block - 1) / block;
            if (parallel && blocks > 1) {
                #pragma omp parallel for num_threads(opt.threads) reduction(|:meetings)
                for (std::size_t b = 0; b < blocks; ++b)
                    meetings |= commit(seen.data(), current.data(), next.data(), b * block,
                                       std::min(g.n, (b + 1) * block), selected, still_active);
            } else {
                meetings = commit(seen.data(), current.data(), next.data(), 0, g.n, selected, still_active);
            }
            ++level[side];
            if (!bidirectional) {
                meetings = 0;
                for (std::size_t i = 0; i < count; ++i)
                    if (seen[queries[base + i].target] & (std::uint64_t(1) << i)) meetings |= std::uint64_t(1) << i;
            }
            meetings &= active;
            for (std::size_t i = 0; i < count; ++i)
                if (meetings & (std::uint64_t(1) << i)) out.distances[base + i] = level[0] + level[1];
            active &= ~meetings;
            if (opt.profile) {
                RoundProfile record;
                record.query_index = base; record.query_count = count;
                record.round = level[0] + level[1]; record.side = side;
                record.frontier_vertices = frontier.size(); record.frontier_edges = scans;
                record.parallel = parallel;
                record.relaxation_seconds = merge_start - propagation_start;
                record.merge_seconds = omp_get_wtime() - merge_start;
                for (auto seconds : atomic_times) record.atomic_worker_seconds += seconds;
                out.profile.push_back(record);
            }
            // Only ONE direction advances before each meeting test. Both searched
            // balls are disjoint before this level, so the first intersection has
            // exact distance Lf+Lb. Advancing both sides first breaks odd lengths.
        }
    }
    out.seconds = omp_get_wtime() - start;
    return out;
}

BatchResult run_queries(const Graph& g, const std::vector<Query>& queries,
                        const std::string& algorithm, const Options& opt) {
    check_options(opt);
    for (auto q : queries) check_query(g, q);
    if (algorithm == "orionet-et" || algorithm == "orionet-bids" || algorithm == "orionet-multi") {
#ifdef PDC_WITH_ORIONET
        if (algorithm == "orionet-multi") return run_orionet_multi(g, queries, opt);
        return run_orionet_single(g, queries, opt, algorithm == "orionet-bids");
#else
        throw std::runtime_error("Original Orionet support requires: make orionet; then use ./build/ppsp-orionet");
#endif
    }
    if (algorithm == "bitbfs" || algorithm == "msbfs") return bit_batch_search(g, queries, opt, algorithm == "bitbfs");
    if (algorithm == "bfs") {
        if (!g.unit_weight) throw std::runtime_error("BFS requires unit weights");
        auto ws = make_bfs_workspace(g.n);
        BatchResult out;
        out.distances.resize(queries.size());
        auto start = omp_get_wtime();
        for (std::size_t i = 0; i < queries.size(); ++i) {
            auto result = bfs_search(g, queries[i], ws);
            out.distances[i] = result.distance; add_stats(out.stats, result.stats);
        }
        out.seconds = omp_get_wtime() - start;
        return out;
    }
    const bool inter = algorithm == "inter" || algorithm == "adaptive";
    const bool adaptive = algorithm == "adaptive";
    const bool seq = algorithm == "dijkstra" || algorithm == "bidijkstra" || algorithm == "serial";
    const bool par = algorithm == "et" || algorithm == "bids" || algorithm == "balanced" || algorithm == "intra";
    if (!inter && !seq && !par) throw std::runtime_error("Unknown algorithm: " + algorithm);
    BatchResult out;
    out.distances.resize(queries.size(), INF);
    auto append_profile = [&](const Result& result, std::size_t query, unsigned attempt) {
        if (!opt.profile) return;
        for (auto row : result.profile) { row.query_index = query; row.attempt = attempt; out.profile.push_back(row); }
    };
    if (queries.empty()) return out;
    if (seq) {
        auto ws = make_sequential_workspace(g.n);
        auto start = omp_get_wtime();
        for (std::size_t i = 0; i < queries.size(); ++i) {
            auto result = sequential_search(g, queries[i], ws, algorithm != "dijkstra");
            out.distances[i] = result.distance; add_stats(out.stats, result.stats);
        }
        out.seconds = omp_get_wtime() - start;
    } else if (par) {
        auto ws = make_parallel_workspace(g.n, opt.threads);
        auto start = omp_get_wtime();
        for (std::size_t i = 0; i < queries.size(); ++i) {
            auto result = parallel_search(g, queries[i], ws, opt, algorithm != "et",
                algorithm == "balanced" || (algorithm == "intra" && opt.batch_kernel == "balanced"));
            out.distances[i] = result.distance; add_stats(out.stats, result.stats);
            append_profile(result, i, 0);
        }
        out.seconds = omp_get_wtime() - start;
    } else {
        const auto workers = std::min<std::size_t>(opt.threads, queries.size());
        const bool balanced = opt.batch_kernel == "balanced";
        Options one_thread = opt; one_thread.threads = 1;
        std::vector<SequentialWorkspace> ws;
        std::vector<ParallelWorkspace> balanced_ws;
        for (std::size_t i = 0; i < workers; ++i) {
            if (balanced) balanced_ws.push_back(make_parallel_workspace(g.n, 1));
            else ws.push_back(make_sequential_workspace(g.n));
        }
        std::vector<ThreadBuffer> local(workers); // cache-line padded worker counters
        std::vector<unsigned char> deferred(queries.size(), 0);
        std::vector<std::vector<RoundProfile>> profiles(opt.profile ? queries.size() : 0);
        ParallelWorkspace parallel_ws;
        if (adaptive) parallel_ws = make_parallel_workspace(g.n, opt.threads);
        omp_sched_t previous; int previous_chunk;
        omp_get_schedule(&previous, &previous_chunk);
        auto schedule = opt.schedule == "static" ? omp_sched_static : opt.schedule == "guided" ? omp_sched_guided : omp_sched_dynamic;
        omp_set_schedule(schedule, 1);
        auto start = omp_get_wtime();
        #pragma omp parallel num_threads(workers)
        {
            const auto tid = omp_get_thread_num();
            #pragma omp for schedule(runtime)
            for (std::size_t i = 0; i < queries.size(); ++i) {
                // C1 and C3 compose through the same search function. With a
                // one-thread workspace its hot loop is a normal serial loop;
                // the outer team alone provides parallelism in this phase.
                auto result = balanced
                    ? parallel_search(g, queries[i], balanced_ws[tid], one_thread, true, true, adaptive ? opt.work_cap : 0)
                    : sequential_search(g, queries[i], ws[tid], true, adaptive ? opt.work_cap : 0);
                add_stats(local[tid].stats, result.stats);
                if (opt.profile) profiles[i] = std::move(result.profile);
                if (!result.complete) deferred[i] = 1;
                else out.distances[i] = result.distance;
            }
        }
        if (opt.profile) for (std::size_t i = 0; i < queries.size(); ++i)
            for (auto row : profiles[i]) { row.query_index = i; out.profile.push_back(row); }
        // No nested teams or oversubscription: finish the inter-query phase,
        // then give the whole team to expensive queries. Restart cost is included.
        for (std::size_t i = 0; i < queries.size(); ++i) if (deferred[i]) {
            ++out.stats.deferred_queries;
            auto result = parallel_search(g, queries[i], parallel_ws, opt, true, balanced);
            out.distances[i] = result.distance; add_stats(out.stats, result.stats);
            append_profile(result, i, 1);
        }
        out.seconds = omp_get_wtime() - start;
        for (const auto& worker : local) add_stats(out.stats, worker.stats);
        omp_set_schedule(previous, previous_chunk);
    }
    return out;
}
} // namespace pdc
