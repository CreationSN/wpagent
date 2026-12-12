/**
 * "Menu Item" block. Plain JavaScript (no build step needed).
 *
 * Saved HTML (the Python site script writes exactly this, keep them in sync):
 * <div class="wp-block-olive-menu-item olive-menu-item">
 *   <div class="olive-menu-item__row">
 *     <span class="olive-menu-item__name">…</span>
 *     <span class="olive-menu-item__dots" aria-hidden="true"> · </span>
 *     <span class="olive-menu-item__price">…</span>
 *   </div>
 *   <p class="olive-menu-item__desc">…</p>   (only if set)
 *   <p class="olive-menu-item__tags">…</p>   (only if set)
 * </div>
 *
 * The " · " inside the dots keeps "Dish · 12.00 €" readable as text for the chatbot.
 */
( function ( blocks, element, blockEditor ) {
	var el = element.createElement;
	var RichText = blockEditor.RichText;
	var useBlockProps = blockEditor.useBlockProps;

	function dots() {
		return el( 'span', { className: 'olive-menu-item__dots', 'aria-hidden': 'true' }, ' · ' );
	}

	blocks.registerBlockType( 'olive/menu-item', {
		edit: function ( props ) {
			var a = props.attributes;
			var set = props.setAttributes;
			return el(
				'div',
				useBlockProps( { className: 'olive-menu-item' } ),
				el(
					'div',
					{ className: 'olive-menu-item__row' },
					el( RichText, {
						tagName: 'span',
						className: 'olive-menu-item__name',
						value: a.name,
						allowedFormats: [],
						placeholder: 'Dish name',
						onChange: function ( v ) { set( { name: v } ); },
					} ),
					dots(),
					el( RichText, {
						tagName: 'span',
						className: 'olive-menu-item__price',
						value: a.price,
						allowedFormats: [],
						placeholder: '0.00 €',
						onChange: function ( v ) { set( { price: v } ); },
					} )
				),
				el( RichText, {
					tagName: 'p',
					className: 'olive-menu-item__desc',
					value: a.description,
					allowedFormats: [ 'core/italic' ],
					placeholder: 'Short description (optional)',
					onChange: function ( v ) { set( { description: v } ); },
				} ),
				el( RichText, {
					tagName: 'p',
					className: 'olive-menu-item__tags',
					value: a.tags,
					allowedFormats: [],
					placeholder: 'Tags, e.g. V, GF (optional)',
					onChange: function ( v ) { set( { tags: v } ); },
				} )
			);
		},

		save: function ( props ) {
			var a = props.attributes;
			return el(
				'div',
				useBlockProps.save( { className: 'olive-menu-item' } ),
				el(
					'div',
					{ className: 'olive-menu-item__row' },
					el( RichText.Content, { tagName: 'span', className: 'olive-menu-item__name', value: a.name } ),
					dots(),
					el( RichText.Content, { tagName: 'span', className: 'olive-menu-item__price', value: a.price } )
				),
				a.description
					? el( RichText.Content, { tagName: 'p', className: 'olive-menu-item__desc', value: a.description } )
					: null,
				a.tags
					? el( RichText.Content, { tagName: 'p', className: 'olive-menu-item__tags', value: a.tags } )
					: null
			);
		},
	} );
} )( window.wp.blocks, window.wp.element, window.wp.blockEditor );
