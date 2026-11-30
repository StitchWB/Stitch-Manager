/* eslint-disable @typescript-eslint/no-require-imports -- ESLint plugins must be CommonJS */
const path = require('path');

/**
 * Detects hardcoded UI patterns that should use UI-kit components.
 */

function isUiKitFile(filename) {
  return filename.includes(path.join('src', 'components', 'ui'));
}

/**
 * Collects every string literal that feeds `className`: plain literals,
 * template literals, and arguments of cn()/clsx()/twMerge()/cva()-style calls
 * (any CallExpression — argument names are irrelevant), including conditional,
 * logical, array and object-key branches.
 */
function collectClassStrings(node) {
  const attr = node.attributes.find(
    (a) => a.type === 'JSXAttribute' && a.name?.name === 'className'
  );
  if (!attr || !attr.value) return [];
  const out = [];
  const walk = (n) => {
    if (!n) return;
    switch (n.type) {
      case 'Literal':
        if (typeof n.value === 'string') out.push(n.value);
        return;
      case 'TemplateLiteral':
        n.quasis.forEach(q => out.push(q.value.cooked || ''));
        n.expressions.forEach(walk);
        return;
      case 'CallExpression':
        n.arguments.forEach(walk);
        return;
      case 'ConditionalExpression':
        walk(n.consequent);
        walk(n.alternate);
        return;
      case 'LogicalExpression':
        walk(n.right);
        return;
      case 'ArrayExpression':
        n.elements.forEach(walk);
        return;
      case 'ObjectExpression':
        n.properties.forEach(p => {
          if (p.type === 'Property') walk(p.key);
        });
        return;
      default:
        return;
    }
  };
  if (attr.value.type === 'Literal') out.push(attr.value.value);
  else if (attr.value.type === 'JSXExpressionContainer') walk(attr.value.expression);
  return out.filter(Boolean);
}

/** Hex colors in `style={{ ... }}` literal values. */
function collectStyleHexes(node) {
  const attr = node.attributes.find(
    (a) => a.type === 'JSXAttribute' && a.name?.name === 'style'
  );
  if (!attr || attr.value?.type !== 'JSXExpressionContainer') return [];
  const expr = attr.value.expression;
  if (expr.type !== 'ObjectExpression') return [];
  const hexes = [];
  expr.properties.forEach(p => {
    if (
      p.type === 'Property' &&
      p.value?.type === 'Literal' &&
      typeof p.value.value === 'string' &&
      /^#[0-9a-fA-F]{3,8}$/.test(p.value.value.trim())
    ) {
      hexes.push(p.value.value);
    }
  });
  return hexes;
}

module.exports = {
  rules: {
    'no-hardcoded-ui': {
      meta: {
        type: 'suggestion',
        docs: {
          description: 'Detect hardcoded UI patterns that should use UI-kit components',
          category: 'Best Practices',
          recommended: true,
        },
        schema: [],
        messages: {
          hardcodedDropdown:
            'Hardcoded dropdown detected (absolute/fixed + z-index + shadow + bg). Use DropdownMenu or PopoverPanel instead.',
          hardcodedCard:
            'Hardcoded card section detected (bg-[#...] + border + rounded). Use Card, GlassCard, or StatCard component instead.',
          hardcodedModal:
            'Hardcoded modal/sidebar detected (fixed/absolute + backdrop blur + bg-black/...). Use Modal, ActionDialog, or ConfirmDialog component instead.',
          hardcodedStickyHeader:
            'Hardcoded sticky header/bar detected (sticky + z-index + backdrop-blur). Use StickyToolbar or ListHeaderRow component instead.',
          hardcodedBadge:
            'Hardcoded badge/chip detected (px-2 py-0.5 + rounded-full + border). Use Badge component instead.',
          hardcodedColorToken:
            'Hardcoded theme color {{color}} detected. Use theme tokens (bg-vsc-*, bg-void-base, text-primary...) instead.',
          rawZIndex:
            'Raw z-index "{{token}}" detected. Use the named z-index scale (z-behind, z-raised, z-sticky, z-sticky-corner, z-sidebar, z-header, z-overlay, z-modal, z-popover, z-toast, z-tooltip).',
          nonPortaledOverlay:
            'fixed inset-0 overlay without createPortal in this file. Overlays must portal to document.body (see Modal/popover.tsx) or they get trapped under transformed/filtered ancestors.',
          styleHex:
            'Hex color {{color}} in style prop. Use theme tokens or CSS variables instead.',
        },
      },
      create(context) {
        const filename = context.getFilename();
        const inUiKit = isUiKitFile(filename);
        const sourceText = context.getSourceCode().getText();
        const fileUsesPortal = sourceText.includes('createPortal');

        return {
          JSXOpeningElement(node) {
            const classes = collectClassStrings(node).join(' ');
            const className = classes;

            // ── Token rules — apply everywhere, including the kit ──

            // Raw numeric z-index: z-10, z-[70], -z-10, ...
            const rawZ = className.match(/(?:^|\s)-?z-\d+(?:\s|$)|(?:^|\s)-?z-\[\d+\](?:\s|$)/g);
            if (rawZ) {
              rawZ.forEach(t => {
                context.report({ node, messageId: 'rawZIndex', data: { token: t.trim() } });
              });
            }

            // Hex colors in ANY utility prefix: bg-[#..], text-[#..], border-[#..],
            // from-[#..], fill-[#..], shadow-[#..], via arbitrary props.
            const hexColors = className.match(/-\[#([0-9a-fA-F]{3,8})(?:\/[\d.]+)?\]/g);
            if (hexColors) {
              hexColors.forEach(color => {
                context.report({ node, messageId: 'hardcodedColorToken', data: { color } });
              });
            }

            // Hex in style={{ color: '#fff' }}
            collectStyleHexes(node).forEach(color => {
              context.report({ node, messageId: 'styleHex', data: { color } });
            });

            // Non-portaled full-screen overlay. Files that portal via
            // createPortal are fine (Modal/popover live in the kit, exempt).
            if (
              !inUiKit &&
              !fileUsesPortal &&
              /\bfixed\b/.test(className) &&
              /\binset-0\b/.test(className)
            ) {
              context.report({ node, messageId: 'nonPortaledOverlay' });
            }

            if (inUiKit) return;

            // ── Structural pattern rules — kit files are the implementation ──

            // Rule 1: Hardcoded dropdowns / popovers
            if (
              (className.includes('absolute') || className.includes('fixed')) &&
              className.includes('z-') &&
              (className.includes('shadow-') || className.includes('shadow-xl')) &&
              (className.includes('bg-slate-') ||
                className.includes('bg-[#') ||
                className.includes('bg-black'))
            ) {
              context.report({ node, messageId: 'hardcodedDropdown' });
              return;
            }

            // Rule 2: Hardcoded cards / sections
            if (
              className.includes('bg-[#') &&
              className.includes('border') &&
              (className.includes('rounded-xl') || className.includes('rounded-2xl') || className.includes('rounded-lg'))
            ) {
              context.report({ node, messageId: 'hardcodedCard' });
              return;
            }

            // Rule 3: Hardcoded modals / drawers
            if (
              (className.includes('fixed') || className.includes('absolute')) &&
              className.includes('backdrop-blur') &&
              className.includes('bg-black')
            ) {
              context.report({ node, messageId: 'hardcodedModal' });
              return;
            }

            // Rule 4: Hardcoded sticky headers
            if (
              className.includes('sticky') &&
              className.includes('z-') &&
              className.includes('backdrop-blur') &&
              (className.includes('rounded-xl') || className.includes('shadow'))
            ) {
              const tagName = node.parent?.openingElement?.name?.name;
              const attributes = node.parent?.openingElement?.attributes || [];
              const hasBannerRole = attributes.some(
                attr => attr.type === 'JSXAttribute' &&
                  attr.name?.name === 'role' &&
                  attr.value?.value === 'banner'
              );
              if (tagName === 'header' || tagName === 'nav' || hasBannerRole) {
                return;
              }
              context.report({ node, messageId: 'hardcodedStickyHeader' });
              return;
            }

            // Rule 5: Hardcoded badges
            if (
              className.includes('px-2') &&
              className.includes('py-0.5') &&
              className.includes('rounded-full') &&
              className.includes('border')
            ) {
              context.report({ node, messageId: 'hardcodedBadge' });
              return;
            }
          },
        };
      },
    },
    'no-confirm-dialog': {
      meta: {
        type: 'suggestion',
        docs: {
          description:
            'Bans confirmation modals outside the UI kit. The standard confirm pattern is the two-step ConfirmActionButton (first click arms red, second executes).',
          category: 'Best Practices',
          recommended: true,
        },
        schema: [],
        messages: {
          noConfirmDialog:
            'Confirm modals are banned here. Use the UI-kit two-step pattern: ConfirmActionButton (or an armed two-step state) instead of ConfirmDialog.',
        },
      },
      create(context) {
        // Skip files inside src/components/ui/ (the kit itself hosts ConfirmDialog)
        const filename = context.getFilename();
        if (isUiKitFile(filename)) {
          return {};
        }

        return {
          JSXOpeningElement(node) {
            if (node.name.type === 'JSXIdentifier' && node.name.name === 'ConfirmDialog') {
              context.report({ node, messageId: 'noConfirmDialog' });
            }
          },
        };
      },
    },
  },
};
