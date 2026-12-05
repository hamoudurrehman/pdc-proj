#include "ppsp.hpp"
#include <algorithm>
#include <map>
#include <omp.h>
#include <stdexcept>

namespace pdc {
namespace {
bool write_min(std::atomic<Distance>& cell, Distance value, Distance& previous) {
    previous = cell.load();
    while (value < previous) {
        if (cell.compare_exchange_weak(previous, value)) return true;
    }
    return false;
}
void lower_mu(std::atomic<Distance>& mu, Distance value) {
    Distance previous;
    write_min(mu, value, previous);
}
bool pruned(Distance distance, Distance mu, bool bidirectional,
            bool balanced, Distance opposite_radius) {
    if (distance == INF) return true;
    if (mu == INF) return false;
    if (balanced) return add_distance(distance, opposite_radius) >= mu;
    // ceil(mu/2), not integer floor(mu/2). Avoid both odd-distance errors
    // and overflow from comparing 2*distance to mu.
    return bidirectional ? distance >= mu / 2 + mu % 2 : distance >= mu;
}
void append_tasks(const Graph& g, ParallelWorkspace& ws, std::size_t id, std::size_t grain) {
    const auto u = id / 2;
    for (auto begin = g.offset[u]; begin < g.offset[u + 1];) {
        auto end = begin + std::min(grain, g.offset[u + 1] - begin);
        ws.tasks.push_back({id, begin, end}); begin = end;
    }
}
void clear_local(ParallelWorkspace& ws) {
    for (auto& b : ws.local) { b.updates.clear(); b.touched.clear(); b.stats = {}; b.atomic_seconds = 0; }
}
RoundProfile relax_tasks(const Graph& g, Query q, ParallelWorkspace& ws, const Options& opt,
                 std::atomic<Distance>& mu, bool bidirectional, bool balanced,
                 const Distance radius[2], Stats& stats) {
    RoundProfile record;
    const double start = opt.profile ? omp_get_wtime() : 0;
    std::uint64_t work = 0;
    for (auto task : ws.tasks) {
        work += task.end - task.begin;
        if (task.begin == g.offset[task.id / 2]) ++record.frontier_vertices;
    }
    const bool parallel = opt.threads > 1 && work >= opt.parallel_threshold && ws.tasks.size() > 1;
    ++stats.rounds;
    if (parallel) ++stats.parallel_rounds;
    // Edge chunks, rather than just vertices, let multiple workers share a hub.
    // Each worker owns its output buffers; queued[] deduplicates the next frontier.
    auto process = [&](std::size_t i, ThreadBuffer& local) {
            auto task = ws.tasks[i];
            const auto side = task.id & 1;
            const auto u = task.id / 2;
            const auto du = ws.distance[task.id].load();
            if (pruned(du, mu.load(), bidirectional, balanced, radius[1 - side])) return;
            if (task.begin == g.offset[u]) ++local.stats.vertices_expanded;
            for (auto e = task.begin; e < task.end; ++e) {
                ++local.stats.edges_scanned;
                const auto v = g.neighbor[e];
                const std::size_t id = std::size_t(v) * 2 + side;
                const auto candidate = add_distance(du, g.weight[e]);
                Distance old;
                const double atomic_start = opt.profile ? omp_get_wtime() : 0;
                const bool changed = write_min(ws.distance[id], candidate, old);
                if (opt.profile) local.atomic_seconds += omp_get_wtime() - atomic_start;
                if (!changed) continue;
                if (old == INF) local.touched.push_back(id);
                // Sequentially consistent distance CAS/loads ensure concurrent
                // forward/backward discoveries cannot BOTH miss their meeting.
                // Update mu BEFORE deciding whether the new vertex is pruned.
                if (bidirectional || v == q.target) {
                    const double update_start = opt.profile ? omp_get_wtime() : 0;
                    if (bidirectional) lower_mu(mu, add_distance(candidate, ws.distance[id ^ 1].load()));
                    else lower_mu(mu, candidate);
                    if (opt.profile) local.atomic_seconds += omp_get_wtime() - update_start;
                }
                if (pruned(candidate, mu.load(), bidirectional, balanced, radius[1 - side])) continue;
                if (balanced || !ws.queued[id].exchange(true)) local.updates.push_back({id, candidate});
            }
    };
    if (parallel) {
        // Tasks already split adjacency lists. Keep enough chunks available so
        // a small number of hubs cannot all land on one worker.
        const int chunk = static_cast<int>(std::max<std::size_t>(1,
            std::min<std::size_t>(16, ws.tasks.size() / (std::size_t(opt.threads) * 4))));
        #pragma omp parallel num_threads(opt.threads)
        {
            auto& local = ws.local[omp_get_thread_num()];
            #pragma omp for schedule(dynamic, chunk)
            for (std::size_t i = 0; i < ws.tasks.size(); ++i) process(i, local);
        }
    } else {
        // Avoid even a serialized OpenMP region for small frontiers.
        for (std::size_t i = 0; i < ws.tasks.size(); ++i) process(i, ws.local[0]);
    }
    for (auto& b : ws.local) {
        add_stats(stats, b.stats);
        ws.touched.insert(ws.touched.end(), b.touched.begin(), b.touched.end());
        record.atomic_worker_seconds += b.atomic_seconds;
    }
    record.frontier_edges = work; record.parallel = parallel; record.round = stats.rounds;
    if (opt.profile) record.relaxation_seconds = omp_get_wtime() - start;
    return record;
}

Result shared_threshold(const Graph& g, Query q, ParallelWorkspace& ws,
                        const Options& opt, bool bidirectional, std::uint64_t cap) {
    Result out;
    std::atomic<Distance> mu(INF);
    Distance theta = 0;
    const Distance radius[2] = {0, 0};
    ws.frontier = {std::size_t(q.source) * 2};
    if (bidirectional) ws.frontier.push_back(std::size_t(q.target) * 2 + 1);
    while (!ws.frontier.empty()) {
        clear_local(ws); ws.tasks.clear(); ws.next.clear();
        Distance minimum = INF;
        for (auto id : ws.frontier) {
            ws.queued[id].store(false);
            auto d = ws.distance[id].load();
            if (!pruned(d, mu.load(), bidirectional, false, 0)) minimum = std::min(minimum, d);
        }
        if (minimum == INF) break;
        if (cap && out.stats.edges_scanned >= cap) {
            out.complete = false; break;
        }
        theta = add_distance(theta, opt.delta);
        if (theta < minimum) {
            // Skip thresholds with no work; this does not change extracted sets.
            theta = minimum - minimum % opt.delta;
            if (theta < minimum) theta = add_distance(theta, opt.delta);
        }
        for (auto id : ws.frontier) {
            auto d = ws.distance[id].load();
            if (pruned(d, mu.load(), bidirectional, false, 0)) continue;
            if (d <= theta) append_tasks(g, ws, id, opt.edge_grain);
            else { ws.queued[id].store(true); ws.next.push_back(id); }
        }
        auto record = relax_tasks(g, q, ws, opt, mu, bidirectional, false, radius, out.stats);
        const double merge_start = opt.profile ? omp_get_wtime() : 0;
        // Prefix offsets give disjoint destinations for merging thread buffers.
        std::vector<std::size_t> offsets(ws.local.size() + 1, ws.next.size());
        for (std::size_t i = 0; i < ws.local.size(); ++i) offsets[i + 1] = offsets[i] + ws.local[i].updates.size();
        ws.next.resize(offsets.back());
        auto copy_buffer = [&](std::size_t i) {
            for (std::size_t j = 0; j < ws.local[i].updates.size(); ++j)
                ws.next[offsets[i] + j] = ws.local[i].updates[j].id;
        };
        if (opt.threads > 1 && ws.next.size() > 8192) {
            #pragma omp parallel for num_threads(opt.threads)
            for (std::size_t i = 0; i < ws.local.size(); ++i) copy_buffer(i);
        } else {
            for (std::size_t i = 0; i < ws.local.size(); ++i) copy_buffer(i);
        }
        ws.frontier.swap(ws.next);
        if (opt.profile) {
            record.merge_seconds = omp_get_wtime() - merge_start;
            out.profile.push_back(record);
        }
    }
    out.distance = mu.load();
    return out;
}

using Buckets = std::map<Distance, std::vector<FrontierItem>>;
void clean_first_bucket(Buckets& buckets, const ParallelWorkspace& ws) {
    while (!buckets.empty()) {
        auto& items = buckets.begin()->second;
        items.erase(std::remove_if(items.begin(), items.end(), [&](FrontierItem item) {
            return item.distance != ws.distance[item.id].load();
        }), items.end());
        if (!items.empty()) return;
        buckets.erase(buckets.begin());
    }
}
std::uint64_t bucket_volume(const Graph& g, const std::vector<FrontierItem>& items, const Options& opt) {
    std::uint64_t volume = 0;
    if (opt.threads > 1 && items.size() >= 4096) {
        #pragma omp parallel for num_threads(opt.threads) reduction(+:volume)
        for (std::size_t i = 0; i < items.size(); ++i) {
            auto u = items[i].id / 2; volume += g.offset[u + 1] - g.offset[u];
        }
    } else {
        for (auto item : items) { auto u = item.id / 2; volume += g.offset[u + 1] - g.offset[u]; }
    }
    return volume;
}

Result balanced_buckets(const Graph& g, Query q, ParallelWorkspace& ws, const Options& opt,
                        std::uint64_t cap) {
    Result out;
    Buckets buckets[2];
    buckets[0][0].push_back({std::size_t(q.source) * 2, 0});
    buckets[1][0].push_back({std::size_t(q.target) * 2 + 1, 0});
    std::atomic<Distance> mu(INF);
    bool alternate = false;
    while (true) {
        clean_first_bucket(buckets[0], ws); clean_first_bucket(buckets[1], ws);
        if (buckets[0].empty() || buckets[1].empty()) break;
        Distance radius[2] = {buckets[0].begin()->first * opt.delta,
                              buckets[1].begin()->first * opt.delta};
        if (mu.load() != INF && add_distance(radius[0], radius[1]) >= mu.load()) break;
        if (cap && out.stats.edges_scanned >= cap) { out.complete = false; break; }
        auto a = bucket_volume(g, buckets[0].begin()->second, opt);
        auto b = bucket_volume(g, buckets[1].begin()->second, opt);
        const int side = a == b ? int(alternate = !alternate) : int(a > b);
        const auto bucket = buckets[side].begin()->first;
        // C1 correctness condition: close this entire bucket, including every
        // same-bucket relaxation, before increasing its radius or switching sides.
        // Scanning all edges (including heavy edges) is a simple label-correcting
        // bucket implementation, not the classic light/heavy-edge optimization.
        while (true) {
            auto found = buckets[side].find(bucket);
            if (found == buckets[side].end()) break;
            // C3 may interrupt only at a round boundary, after all workers have
            // joined. A partially closed bucket is NEVER reported as complete.
            if (cap && out.stats.edges_scanned >= cap) {
                out.complete = false; out.distance = mu.load(); return out;
            }
            auto items = std::move(found->second); buckets[side].erase(found);
            clear_local(ws); ws.tasks.clear();
            for (auto item : items)
                if (item.distance == ws.distance[item.id].load()) append_tasks(g, ws, item.id, opt.edge_grain);
            auto record = relax_tasks(g, q, ws, opt, mu, true, true, radius, out.stats);
            const double merge_start = opt.profile ? omp_get_wtime() : 0;
            for (auto& local : ws.local)
                for (auto item : local.updates)
                    if (item.distance == ws.distance[item.id].load())
                        buckets[side][item.distance / opt.delta].push_back(item);
            if (opt.profile) {
                record.side = side; record.merge_seconds = omp_get_wtime() - merge_start;
                out.profile.push_back(record);
            }
        }
    }
    out.distance = mu.load();
    return out;
}
} // namespace

ParallelWorkspace make_parallel_workspace(std::size_t n, int threads) {
    if (threads < 1) throw std::runtime_error("Invalid workspace thread count");
    ParallelWorkspace ws;
    ws.size = n * 2;
    ws.distance = std::make_unique<std::atomic<Distance>[]>(ws.size);
    ws.queued = std::make_unique<std::atomic<bool>[]>(ws.size);
    ws.local.resize(threads);
    for (std::size_t i = 0; i < ws.size; ++i) {
        ws.distance[i].store(INF); ws.queued[i].store(false);
    }
    return ws;
}

Result parallel_search(const Graph& g, Query q, ParallelWorkspace& ws,
                       const Options& opt, bool bidirectional, bool balanced, std::uint64_t cap) {
    check_query(g, q); check_options(opt);
    if (ws.size != 2 * g.n || ws.local.size() < std::size_t(opt.threads))
        throw std::runtime_error("Parallel workspace size/thread mismatch");
    if (balanced && !bidirectional) throw std::runtime_error("Balanced search is bidirectional");
    // Reuse allocations and reset only visited entries, especially important
    // for short queries on large graphs.
    for (auto id : ws.touched) { ws.distance[id].store(INF); ws.queued[id].store(false); }
    ws.touched.clear();
    if (q.source == q.target) { Result r; r.distance = 0; return r; }
    const std::size_t s = std::size_t(q.source) * 2, t = std::size_t(q.target) * 2 + 1;
    ws.distance[s].store(0); ws.touched.push_back(s);
    if (bidirectional) { ws.distance[t].store(0); ws.touched.push_back(t); }
    return balanced ? balanced_buckets(g, q, ws, opt, cap) : shared_threshold(g, q, ws, opt, bidirectional, cap);
}
} // namespace pdc
