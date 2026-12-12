<?php
/**
 * Plugin Name: Site Stats (private)
 * Description: Cookie-free visitor stats. Counts page views, which sections people see and
 *              what they click, and passes it to the local FastAPI app (SQLite). Shows a
 *              summary on the WP dashboard.
 * Version:     0.1.0
 *
 * Privacy:
 * - no cookies, nothing stored in the browser
 * - the IP address is never stored or sent on; we only send a daily visitor code
 *   (hash of IP + browser + a secret that changes every day)
 * - logged-in users, bots, and browsers with "Do Not Track" / "Global Privacy Control" are skipped
 *
 * Needs RAG_SYNC_SECRET (and optionally RAG_SYNC_URL) in wp-config.php, like rag-sync.php.
 */

if (!defined('ABSPATH')) {
    exit;
}

const SITE_STATS_MAX_EVENTS = 30;   // per request

function site_stats_backend(): string {
    return rtrim(defined('RAG_SYNC_URL') ? RAG_SYNC_URL : 'http://127.0.0.1:8000', '/');
}

function site_stats_is_bot(string $ua): bool {
    return $ua === '' || (bool) preg_match('/bot|crawl|spider|slurp|headless|lighthouse|curl|wget|python|httpclient|preview/i', $ua);
}

/** Same person + same browser + same day = same code. Next day it is a different code. */
function site_stats_visitor_code(): string {
    $ip = $_SERVER['REMOTE_ADDR'] ?? '';
    $ua = $_SERVER['HTTP_USER_AGENT'] ?? '';
    $daily_secret = wp_salt('auth') . gmdate('Y-m-d');
    return substr(hash_hmac('sha256', $ip . '|' . $ua, $daily_secret), 0, 16);
}

function site_stats_clean(string $value, int $max): string {
    $value = trim(preg_replace('/\s+/u', ' ', wp_strip_all_tags($value)));
    return mb_substr($value, 0, $max);
}

// ------------------------------------------------------------------ 1. tracker script
add_action('wp_enqueue_scripts', function () {
    if (is_user_logged_in() || is_admin()) {
        return;   // the owner editing the site should not count as a visitor
    }
    $handle = 'site-stats';
    wp_register_script($handle, '', [], '0.1.0', ['in_footer' => true, 'strategy' => 'defer']);
    wp_enqueue_script($handle);
    wp_add_inline_script($handle, 'window.siteStats=' . wp_json_encode([
        'url' => esc_url_raw(rest_url('site-stats/v1/collect')),
    ]) . ';' . site_stats_js());
});

function site_stats_js(): string {
    return <<<'JS'
(function () {
  "use strict";
  var cfg = window.siteStats;
  if (!cfg || !navigator.sendBeacon) return;
  if (navigator.globalPrivacyControl || navigator.doNotTrack === "1") return;

  var queue = [], timer = null;
  function flush() {
    clearTimeout(timer); timer = null;
    if (!queue.length) return;
    var body = JSON.stringify({ events: queue.splice(0, 30) });
    navigator.sendBeacon(cfg.url, new Blob([body], { type: "application/json" }));
    if (queue.length) flush();
  }
  function track(ev) {
    queue.push(ev);
    if (!timer) timer = setTimeout(flush, 3000);
  }
  function text(el) { return (el.textContent || "").replace(/\s+/g, " ").trim().slice(0, 60); }

  // Page view (+ which other website sent the visitor, domain only)
  var ref = "";
  try {
    var r = document.referrer ? new URL(document.referrer) : null;
    if (r && r.host !== location.host) ref = r.hostname.replace(/^www\./, "");
  } catch (e) {}
  track({ type: "pageview", path: location.pathname, referrer: ref });
  flush();

  // Sections = each <h2> plus the content under it (until the next <h2> lower on the page).
  // "Seen" = the section fills a good part of the screen (or fits on it) for about 0.75 s.
  var headings = Array.prototype.slice.call(document.querySelectorAll("main h2"))
    .filter(function (h) { return text(h); });
  function sectionName(h) { return h.getAttribute("data-stats-section") || text(h); }
  var STEP = 250, NEEDED = 750, seenTime = new Map(), seen = new Set();
  var main = document.querySelector("main") || document.body;
  var poll = setInterval(function () {
    if (document.visibilityState !== "visible") return;
    var vh = window.innerHeight, pageBottom = main.getBoundingClientRect().bottom;
    var tops = headings.map(function (h) { return h.getBoundingClientRect().top; });
    headings.forEach(function (h, i) {
      var name = sectionName(h);
      if (seen.has(name)) return;
      var bottom = pageBottom;   // next heading that starts lower (side-by-side columns share a top)
      tops.forEach(function (t) { if (t > tops[i] + 5 && t < bottom) bottom = t; });
      var height = bottom - tops[i];
      var onScreen = Math.min(bottom, vh) - Math.max(tops[i], 0);
      if (onScreen > 0 && onScreen >= Math.min(vh * 0.3, height * 0.8)) {
        seenTime.set(name, (seenTime.get(name) || 0) + STEP);
        if (seenTime.get(name) >= NEEDED) {
          seen.add(name);
          track({ type: "section", path: location.pathname, section: name });
        }
      }
    });
    if (seen.size >= headings.length) clearInterval(poll);
  }, STEP);

  // Clicks on links and buttons, with the section they are in
  function sectionOf(el) {
    if (el.closest("header")) return "Header";
    if (el.closest("footer")) return "Footer";
    var name = "";
    headings.forEach(function (h) {
      if (h === el || (h.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING)) name = sectionName(h);
    });
    return name || "Top banner";
  }
  document.addEventListener("click", function (e) {
    var el = e.target.closest && e.target.closest("a, button");
    if (!el) return;
    var href = el.getAttribute("href") || "";
    var label = el.getAttribute("data-stats-label") ||
      (href.indexOf("tel:") === 0 ? "Phone call" : href.indexOf("mailto:") === 0 ? "Email" : "") ||
      text(el) || el.getAttribute("aria-label") || "(link)";
    track({ type: "click", path: location.pathname, section: sectionOf(el), label: label });
    if (href && href.charAt(0) !== "#" && href.indexOf("/#") !== 0) flush();  // leaving the page
  }, true);

  document.addEventListener("visibilitychange", function () { if (document.visibilityState === "hidden") flush(); });
  window.addEventListener("pagehide", flush);
})();
JS;
}

// ------------------------------------------------------------------ 2. receive events
add_action('rest_api_init', function () {
    register_rest_route('site-stats/v1', '/collect', [
        'methods'             => 'POST',
        'permission_callback' => '__return_true',   // public on purpose: anonymous visitors send it
        'callback'            => 'site_stats_collect',
    ]);
});

function site_stats_collect(WP_REST_Request $request) {
    $ua = $_SERVER['HTTP_USER_AGENT'] ?? '';
    if (site_stats_is_bot($ua) || !defined('RAG_SYNC_SECRET') || RAG_SYNC_SECRET === '') {
        return new WP_REST_Response(null, 204);
    }
    $events = [];
    foreach (array_slice((array) $request->get_param('events'), 0, SITE_STATS_MAX_EVENTS) as $e) {
        if (!is_array($e) || !in_array($e['type'] ?? '', ['pageview', 'section', 'click'], true)) {
            continue;
        }
        $events[] = [
            'type'     => $e['type'],
            'path'     => site_stats_clean((string) ($e['path'] ?? ''), 200),
            'section'  => site_stats_clean((string) ($e['section'] ?? ''), 80),
            'label'    => site_stats_clean((string) ($e['label'] ?? ''), 80),
            'referrer' => preg_replace('/[^a-z0-9.\-]/', '', strtolower((string) ($e['referrer'] ?? ''))),
        ];
    }
    if ($events) {
        wp_remote_post(site_stats_backend() . '/analytics/collect', [
            'timeout'  => 2,
            'blocking' => false,   // the visitor never waits for us
            'headers'  => ['Content-Type' => 'application/json', 'X-Sync-Secret' => RAG_SYNC_SECRET],
            'body'     => wp_json_encode([
                'visitor' => site_stats_visitor_code(),
                'device'  => wp_is_mobile() ? 'mobile' : 'desktop',
                'events'  => $events,
            ]),
        ]);
    }
    return new WP_REST_Response(null, 204);
}

// ------------------------------------------------------------------ 3. dashboard widget
add_action('wp_dashboard_setup', function () {
    if (current_user_can('edit_pages')) {
        wp_add_dashboard_widget('site_stats_widget', 'Website visitors (last 7 days)', 'site_stats_widget');
    }
});

function site_stats_widget(): void {
    $data = get_transient('site_stats_summary');
    if ($data === false) {
        $response = wp_remote_get(site_stats_backend() . '/analytics/summary?days=7', [
            'timeout' => 4,
            'headers' => ['X-Sync-Secret' => defined('RAG_SYNC_SECRET') ? RAG_SYNC_SECRET : ''],
        ]);
        if (is_wp_error($response) || wp_remote_retrieve_response_code($response) !== 200) {
            echo '<p>Stats are not available. Is the local AI service (start.ps1) running?</p>';
            return;
        }
        $data = json_decode(wp_remote_retrieve_body($response), true);
        set_transient('site_stats_summary', $data, MINUTE_IN_SECONDS);
    }
    if (empty($data['visitors'])) {
        echo '<p>No visitors yet. (Logged-in users are not counted; try a private browser window.)</p>';
        return;
    }
    $bar = function (int $percent): string {
        return '<span style="display:inline-block;height:8px;width:' . max(2, $percent) . 'px;'
            . 'max-width:100px;background:#2271b1;border-radius:2px;margin-right:6px"></span>';
    };
    $devices = (array) ($data['devices'] ?? []);
    $mobile  = round(100 * ($devices['mobile'] ?? 0) / max(1, array_sum($devices)));

    echo '<p style="font-size:14px"><strong>' . (int) $data['visitors'] . '</strong> visitors · <strong>'
        . (int) $data['pageviews'] . '</strong> page views · ' . (int) $mobile . '% mobile</p>';

    if (!empty($data['sections'])) {
        echo '<h3 style="margin:12px 0 4px">Sections people saw</h3><table style="width:100%">';
        foreach ($data['sections'] as $s) {
            echo '<tr><td>' . esc_html($s['name']) . '</td><td style="white-space:nowrap">'
                . $bar((int) $s['percent']) . (int) $s['percent'] . '%</td></tr>';
        }
        echo '</table>';
    }
    if (!empty($data['clicks'])) {
        echo '<h3 style="margin:12px 0 4px">Top clicks</h3><ol style="margin-left:18px">';
        foreach ($data['clicks'] as $c) {
            echo '<li>' . esc_html($c['label']) . ($c['section'] ? ' <span style="color:#646970">(' . esc_html($c['section']) . ')</span>' : '')
                . ' – ' . (int) $c['count'] . '</li>';
        }
        echo '</ol>';
    }
    echo '<p style="color:#646970">Private stats: no cookies, no IP addresses stored. Send /stats to the Telegram bot for more.</p>';
}
