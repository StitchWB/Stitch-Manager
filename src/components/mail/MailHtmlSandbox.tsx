import { useEffect, useMemo, useRef, useState } from 'react';
import DOMPurify from 'dompurify';

interface MailHtmlSandboxProps {
  html: string;
  showRemoteImages: boolean;
  className?: string;
}

function isInlineImageReference(rawValue: string): boolean {
  const value = rawValue.trim().replace(/^['"]|['"]$/g, '').toLowerCase();
  return value.startsWith('data:image/') || value.startsWith('cid:');
}

function cssUrlsAreInlineOnly(css: string): boolean {
  for (const match of css.matchAll(/url\(\s*([^)]*?)\s*\)/gi)) {
    if (!isInlineImageReference(match[1])) return false;
  }

  // CSS image-set() also accepts bare string URLs (without url()). Be
  // conservative: any image-set containing a non-inline string is blocked.
  for (const match of css.matchAll(/(?:-webkit-)?image-set\(([^)]*)\)/gi)) {
    const body = match[1];
    const stringUrls = [...body.matchAll(/['"]([^'"]+)['"]/g)].map(item => item[1]);
    if (stringUrls.length === 0) return false;
    if (stringUrls.some(value => !isInlineImageReference(value))) return false;
  }

  return true;
}

/**
 * Structurally remove remote image references after HTML sanitization. This is
 * deliberately conservative for srcset: because the browser may choose any
 * candidate (and data: URLs themselves contain commas), a mixed/ambiguous
 * srcset is removed instead of partially rewritten. Ordinary cid:/data: src
 * values remain available for inline-image rendering.
 */
function stripRemoteImageReferences(cleaned: string): string {
  if (typeof document === 'undefined') return cleaned;

  const template = document.createElement('template');
  template.innerHTML = cleaned;

  template.content.querySelectorAll('img, source').forEach(element => {
    const src = element.getAttribute('src');
    if (src && !isInlineImageReference(src)) {
      element.removeAttribute('src');
      element.setAttribute('data-blocked-src', 'blocked');
    }
    if (element.hasAttribute('srcset')) {
      element.removeAttribute('srcset');
      element.setAttribute('data-blocked-srcset', 'blocked');
    }
  });

  // Legacy HTML backgrounds and video posters can fire the same tracking
  // requests as <img src>. cid:/data: remain allowed.
  template.content.querySelectorAll('[background], [poster]').forEach(element => {
    for (const attr of ['background', 'poster']) {
      const value = element.getAttribute(attr);
      if (value && !isInlineImageReference(value)) {
        element.removeAttribute(attr);
        element.setAttribute(`data-blocked-${attr}`, 'blocked');
      }
    }
  });

  // Inline style attributes are parsed structurally rather than by matching
  // tags/quotes in the serialized HTML. If any image-bearing CSS reference is
  // remote/ambiguous, drop that element's style as a fail-closed measure. The
  // iframe CSP below independently blocks missed remote image fetches.
  template.content.querySelectorAll('[style]').forEach(element => {
    const style = element.getAttribute('style') ?? '';
    if (!cssUrlsAreInlineOnly(style)) {
      element.removeAttribute('style');
      element.setAttribute('data-blocked-css', 'blocked');
    }
  });

  // <style> elements can contain the same url()/image-set() references. The
  // safest practical action is to remove the whole stylesheet only when such
  // a reference is present; benign stylesheets are preserved.
  template.content.querySelectorAll('style').forEach(element => {
    if (!cssUrlsAreInlineOnly(element.textContent ?? '')) {
      element.remove();
    }
  });

  return template.innerHTML;
}

function createCspNonce(): string {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789';
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
    const bytes = new Uint8Array(24);
    crypto.getRandomValues(bytes);
    return [...bytes].map(byte => alphabet[byte % alphabet.length]).join('');
  }
  return Array.from({ length: 24 }, () => alphabet[Math.floor(Math.random() * alphabet.length)]).join('');
}

/**
 * Renders untrusted email HTML in an isolated, opaque-origin iframe. Layers of
 * defense:
 *   1. DOMPurify strips active markup and dangerous URL schemes.
 *   2. Remote images are structurally removed unless explicitly enabled.
 *   3. A per-render CSP blocks unrelated resource types and only allows the
 *      parent-installed resize script through a nonce.
 *   4. sandbox omits allow-same-origin, so even a script bypass cannot read
 *      host cookies/storage or make same-origin requests.
 *
 * Important: `allow-scripts` is intentionally present because the resize
 * helper inside srcDoc must execute. This is NOT a scriptless sandbox. User
 * HTML scripts are still removed by DOMPurify and any residual inline script
 * is blocked by the nonce CSP; the strongest remaining guarantee is isolation
 * in an opaque origin, not absence of script execution.
 */
export function MailHtmlSandbox({ html, showRemoteImages, className }: MailHtmlSandboxProps) {
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const [height, setHeight] = useState<number>(200);
  const cspNonce = useMemo(() => createCspNonce(), []);

  const sanitizedHtml = useMemo(() => {
    const config = {
      USE_PROFILES: { html: true },
      FORBID_TAGS: ['script', 'iframe', 'object', 'embed', 'form', 'meta', 'link'],
      FORBID_ATTR: [
        'onerror',
        'onload',
        'onclick',
        'onmouseover',
        'onfocus',
        'onblur',
        'onchange',
        'onsubmit',
        'formaction',
        'srcdoc',
        'autofocus',
      ],
      ALLOW_DATA_ATTR: false,
      ALLOWED_URI_REGEXP: /^(?:(?:https?|mailto|tel|cid):|data:image\/|[^a-z]|[a-z+.-]+(?:[^a-z+.\-:]|$))/i,
    } as Parameters<typeof DOMPurify.sanitize>[1];

    let cleaned = DOMPurify.sanitize(html, config) as unknown as string;

    if (!showRemoteImages) {
      cleaned = stripRemoteImageReferences(cleaned);
    }

    return cleaned;
  }, [html, showRemoteImages]);

  // Build the iframe document with our base styles. Using srcDoc ensures the
  // iframe inherits no origin from the host and starts with a known clean
  // document. The CSP is per-render and fail-closed: no network connectivity,
  // objects, frames, workers, forms, or media; images are limited to inline
  // data/cid until the user explicitly enables remote http(s) images.
  const srcDoc = useMemo(() => {
    const imgSources = showRemoteImages ? 'data: cid: https: http:' : 'data: cid:';
    const csp = [
      "default-src 'none'",
      `script-src 'nonce-${cspNonce}'`,
      "style-src 'unsafe-inline'",
      `img-src ${imgSources}`,
      'font-src data:',
      "connect-src 'none'",
      'media-src data:',
      "object-src 'none'",
      "frame-src 'none'",
      "worker-src 'none'",
      "manifest-src 'none'",
      "form-action 'none'",
    ].join('; ');

    return `<!DOCTYPE html>
<html>
  <head>
    <meta charset="utf-8" />
    <meta http-equiv="Content-Security-Policy" content="${csp}" />
    <base target="_blank" />
    <style>
      :root { color-scheme: dark; }
      html, body {
        margin: 0;
        padding: 16px;
        background: transparent;
        color: #e2e8f0;
        font: 13px/1.55 -apple-system, BlinkMacSystemFont, Segoe UI, Roboto, Helvetica, Arial, sans-serif;
        word-wrap: break-word;
        overflow-wrap: break-word;
      }
      img { max-width: 100%; height: auto; }
      table { max-width: 100%; }
      a { color: #818cf8; }
      a:hover { color: #a5b4fc; }
      blockquote {
        border-left: 3px solid rgba(148, 163, 184, 0.3);
        margin: 8px 0;
        padding-left: 12px;
        color: #94a3b8;
      }
      pre, code { background: rgba(0,0,0,0.25); padding: 2px 4px; border-radius: 3px; }
      pre { padding: 8px; overflow: auto; }
      [data-blocked-src], [data-blocked-srcset], [data-blocked-css], [data-blocked-background], [data-blocked-poster] {
        outline: 1px dashed rgba(244, 63, 94, 0.5);
        background: rgba(244, 63, 94, 0.08);
        min-width: 32px;
        min-height: 32px;
        display: inline-block;
      }
    </style>
  </head>
  <body>${sanitizedHtml}<script nonce="${cspNonce}">
      // Auto-resize: post the document height to the parent so the iframe can
      // grow without inner scrollbars. This is the only script intentionally
      // allowed by the CSP nonce.
      (function () {
        function postHeight() {
          var h = Math.max(
            document.documentElement.scrollHeight,
            document.body.scrollHeight
          );
          parent.postMessage({ __mailHtmlSandbox: true, height: h }, '*');
        }
        window.addEventListener('load', postHeight);
        if (window.ResizeObserver) {
          new ResizeObserver(postHeight).observe(document.body);
        } else {
          // Capped: 600 ticks ≈ 5 min, or 30 ticks without height change.
          var fallbackTicks = 0;
          var fallbackStableTicks = 0;
          var fallbackLastHeight = -1;
          var fallbackTimer = window.setInterval(function () {
            fallbackTicks += 1;
            var h = Math.max(
              document.documentElement.scrollHeight,
              document.body.scrollHeight
            );
            if (h === fallbackLastHeight) {
              fallbackStableTicks += 1;
            } else {
              fallbackStableTicks = 0;
              fallbackLastHeight = h;
            }
            postHeight();
            if (fallbackTicks >= 600 || fallbackStableTicks >= 30) {
              window.clearInterval(fallbackTimer);
            }
          }, 500);
        }
      })();
    </script></body>
</html>`;
  }, [sanitizedHtml, showRemoteImages, cspNonce]);

  // Listen for height messages from the sandbox.
  useEffect(() => {
    function onMessage(event: MessageEvent) {
      const data = event.data as { __mailHtmlSandbox?: boolean; height?: number } | null;
      if (!data || !data.__mailHtmlSandbox) return;
      if (event.source !== iframeRef.current?.contentWindow) return;

      const next = Math.max(140, Math.min(20000, Number(data.height) || 0));
      if (Number.isFinite(next) && next > 0) {
        setHeight(next);
      }
    }
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, []);

  return (
    <iframe
      ref={iframeRef}
      title="mail-html-sandbox"
      // Scripts are enabled solely for the parent-installed resize helper;
      // user markup remains isolated in an opaque origin. Popups are allowed
      // so user-activated links can open externally without host access.
      sandbox="allow-popups allow-popups-to-escape-sandbox allow-scripts"
      // NOTE: we deliberately do NOT include allow-same-origin. Without it the
      // iframe runs in an opaque origin — even if a script slips past
      // DOMPurify/CSP, it cannot read cookies, localStorage or fetch from our
      // origin.
      referrerPolicy="no-referrer"
      srcDoc={srcDoc}
      style={{
        width: '100%',
        height: `${height}px`,
        border: 0,
        display: 'block',
      }}
      className={className}
    />
  );
}
