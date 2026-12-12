<?php
/**
 * Plugin Name: Restaurant Blocks
 * Description: Custom blocks for the restaurant website. Adds the "Menu Item" block (dish, price, description, dietary tags).
 * Version:     1.0.0
 * Requires at least: 6.5
 * Text Domain: restaurant-blocks
 */

if (!defined('ABSPATH')) {
    exit;
}

add_action('init', function () {
    // Reads blocks/menu-item/block.json (attributes, editor script, styles).
    register_block_type(__DIR__ . '/blocks/menu-item');
});
