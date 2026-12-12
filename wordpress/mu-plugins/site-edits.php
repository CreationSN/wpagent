<?php
/**
 * Plugin Name: Site Edits API
 * Description: Small, safe REST API for the Telegram bot. It can change ONLY a fixed list of
 *              site colors (Global Styles), and only to #RRGGBB values.
 * Version:     0.1.0
 *
 * Why not use the normal /wp/v2/global-styles API? It needs the "edit_theme_options"
 * permission (Administrator). The bot logs in as an Editor on purpose: if its app password
 * ever leaked, an attacker could only do what this file allows, not take over the site.
 *
 *   GET  /wp-json/site-edits/v1/colors              -> current colors + theme palette
 *   POST /wp-json/site-edits/v1/colors {target, color}
 */

if (!defined('ABSPATH')) {
    exit;
}

/** The only things the bot may change. First path = the value we show as "current". */
function site_edits_color_targets(): array {
    return [
        'button'       => ['label' => 'Button background', 'paths' => [['elements', 'button', 'color', 'background']]],
        'button_text'  => ['label' => 'Button text',       'paths' => [['elements', 'button', 'color', 'text']]],
        'button_hover' => ['label' => 'Button hover',      'paths' => [['elements', 'button', ':hover', 'color', 'background']]],
        'link'         => ['label' => 'Links',             'paths' => [['elements', 'link', 'color', 'text']]],
        // The theme gives h2 its own color, so set it together with the general heading color.
        'heading'      => ['label' => 'Headings',          'paths' => [['elements', 'h2', 'color', 'text'], ['elements', 'heading', 'color', 'text']]],
        'background'   => ['label' => 'Page background',   'paths' => [['color', 'background']]],
        'text'         => ['label' => 'Body text',         'paths' => [['color', 'text']]],
    ];
}

function site_edits_palette(): array {
    $palette = wp_get_global_settings(['color', 'palette']);
    $out = [];
    foreach (['theme', 'custom', 'default'] as $origin) {
        foreach ((array) ($palette[$origin] ?? []) as $c) {
            if (!empty($c['slug']) && !empty($c['color']) && !isset($out[$c['slug']])) {
                $out[$c['slug']] = ['name' => $c['name'] ?? $c['slug'], 'color' => $c['color']];
            }
        }
    }
    return $out;
}

/** Turn "var(--wp--preset--color--accent-1)" or "var:preset|color|accent-1" into a hex + name. */
function site_edits_resolve($value, array $palette): array {
    if (!is_string($value) || $value === '') {
        return ['value' => null, 'name' => null];
    }
    if (preg_match('/^var\(--wp--preset--color--([a-z0-9-]+)\)$/', $value, $m)
        || preg_match('/^var:preset\|color\|([a-z0-9-]+)$/', $value, $m)) {
        $p = $palette[$m[1]] ?? null;
        return $p ? ['value' => $p['color'], 'name' => $p['name']] : ['value' => $value, 'name' => null];
    }
    return ['value' => $value, 'name' => null];
}

function site_edits_current_colors(): array {
    $styles  = wp_get_global_styles();   // theme.json + user changes, merged
    $palette = site_edits_palette();
    $out = [];
    foreach (site_edits_color_targets() as $key => $t) {
        $raw = _wp_array_get($styles, $t['paths'][0], null);
        $out[$key] = ['label' => $t['label']] + site_edits_resolve($raw, $palette);
    }
    return $out;
}

function site_edits_get_colors(): WP_REST_Response {
    $palette = [];
    foreach (site_edits_palette() as $p) {
        $palette[] = $p;
    }
    return new WP_REST_Response(['targets' => site_edits_current_colors(), 'palette' => $palette]);
}

function site_edits_set_color(WP_REST_Request $request) {
    $targets = site_edits_color_targets();
    $target  = (string) $request['target'];
    $color   = strtoupper((string) $request['color']);
    // Checked again here, even though register_rest_route already validates the schema.
    if (!isset($targets[$target]) || !preg_match('/^#[0-9A-F]{6}$/', $color)) {
        return new WP_Error('site_edits_invalid', 'Invalid target or color.', ['status' => 400]);
    }

    $before = site_edits_current_colors()[$target];

    $post_id = WP_Theme_JSON_Resolver::get_user_global_styles_post_id();
    $post    = $post_id ? get_post($post_id) : null;
    if (!$post) {
        return new WP_Error('site_edits_no_styles', 'Could not find the Global Styles post.', ['status' => 500]);
    }
    $data = json_decode($post->post_content, true);
    if (!is_array($data)) {
        $data = [];
    }
    $data['version'] = $data['version'] ?? WP_Theme_JSON::LATEST_SCHEMA;
    $data['isGlobalStylesUserThemeData'] = true;
    $styles = isset($data['styles']) && is_array($data['styles']) ? $data['styles'] : [];
    foreach ($targets[$target]['paths'] as $path) {
        _wp_array_set($styles, $path, $color);
    }
    $data['styles'] = $styles;

    $result = wp_update_post(['ID' => $post_id, 'post_content' => wp_slash(wp_json_encode($data))], true);
    if (is_wp_error($result)) {
        return $result;
    }
    if (function_exists('wp_clean_theme_json_cache')) {
        wp_clean_theme_json_cache();
    }

    return new WP_REST_Response([
        'target' => $target,
        'label'  => $targets[$target]['label'],
        'old'    => ['value' => $before['value'], 'name' => $before['name']],
        'new'    => ['value' => $color],
    ]);
}

add_action('rest_api_init', function () {
    // Editors and Administrators. Authors/contributors/subscribers cannot change the design.
    $can_edit = static fn() => current_user_can('edit_others_pages');

    register_rest_route('site-edits/v1', '/colors', [
        [
            'methods'             => 'GET',
            'callback'            => 'site_edits_get_colors',
            'permission_callback' => $can_edit,
        ],
        [
            'methods'             => 'POST',
            'callback'            => 'site_edits_set_color',
            'permission_callback' => $can_edit,
            'args'                => [
                'target' => ['type' => 'string', 'required' => true, 'enum' => array_keys(site_edits_color_targets())],
                'color'  => ['type' => 'string', 'required' => true, 'pattern' => '^#[0-9a-fA-F]{6}$'],
            ],
        ],
    ]);
});
