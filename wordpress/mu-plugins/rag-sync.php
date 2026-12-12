<?php
/**
 * Plugin Name: Local RAG Sync
 * Description: Tells the local FastAPI RAG service when posts/pages change, so Qdrant stays in sync.
 * Version:     0.2.0
 *
 * Install: copy this file to wp-content/mu-plugins/ (create the folder if needed).
 * Configure in wp-config.php (above "That's all, stop editing!"):
 *
 *   define('RAG_SYNC_SECRET', 'same value as SYNC_SECRET in .env');
 *   define('RAG_SYNC_URL', 'http://127.0.0.1:8000');   // optional, this is the default
 *
 * If WordPress runs inside Docker and FastAPI on your Windows host, use
 * http://host.docker.internal:8000 as RAG_SYNC_URL.
 */

if (!defined('ABSPATH')) {
    exit;
}

function rag_sync_url(): string {
    return rtrim(defined('RAG_SYNC_URL') ? RAG_SYNC_URL : 'http://127.0.0.1:8000', '/');
}

function rag_sync_send(string $method, string $path, ?array $body = null): void {
    if (!defined('RAG_SYNC_SECRET') || RAG_SYNC_SECRET === '') {
        error_log('[rag-sync] RAG_SYNC_SECRET is not defined in wp-config.php; skipping.');
        return;
    }
    $args = [
        'method'   => $method,
        'timeout'  => 2,
        // Non-blocking: saving a post never waits for the AI service.
        'blocking' => false,
        'headers'  => [
            'Content-Type'  => 'application/json',
            'X-Sync-Secret' => RAG_SYNC_SECRET,
        ],
    ];
    if ($body !== null) {
        $args['body'] = wp_json_encode($body);
    }
    wp_remote_request(rag_sync_url() . $path, $args);
}

function rag_sync_is_tracked($post): bool {
    return $post instanceof WP_Post && in_array($post->post_type, ['post', 'page'], true);
}

/**
 * Create / update / status change (publish -> draft, etc.).
 * FastAPI re-reads the post via REST and decides: index it or remove it.
 */
add_action('save_post', function ($post_id, $post, $update) {
    if (wp_is_post_autosave($post_id) || wp_is_post_revision($post_id)) {
        return;
    }
    if (!rag_sync_is_tracked($post) || $post->post_status === 'auto-draft') {
        return;
    }
    // Trash is handled by the hook below.
    if ($post->post_status === 'trash') {
        return;
    }
    rag_sync_send('POST', '/sync/post', ['id' => (int) $post_id, 'type' => $post->post_type]);
}, 20, 3);

/** Moved to trash, or permanently deleted. */
function rag_sync_remove($post_id): void {
    $post = get_post($post_id);
    if (!rag_sync_is_tracked($post) || wp_is_post_revision($post_id)) {
        return;
    }
    rag_sync_send('DELETE', '/sync/post/' . (int) $post_id);
}
add_action('wp_trash_post', 'rag_sync_remove');
add_action('before_delete_post', 'rag_sync_remove');

/** Restored from trash: it returns as a draft, so re-check it. */
add_action('untrashed_post', function ($post_id) {
    $post = get_post($post_id);
    if (rag_sync_is_tracked($post)) {
        rag_sync_send('POST', '/sync/post', ['id' => (int) $post_id, 'type' => $post->post_type]);
    }
});
