import { describe, expect, it } from '@jest/globals';
import { render, screen } from '@testing-library/react';
import { MailHtmlSandbox } from '../../../components/mail/MailHtmlSandbox';

function getSrcDoc(): string {
  const iframe = screen.getByTitle('mail-html-sandbox') as HTMLIFrameElement;
  return iframe.getAttribute('srcdoc') ?? (iframe as unknown as { srcdoc?: string }).srcdoc ?? '';
}

describe('MailHtmlSandbox', () => {
  it('structurally blocks remote img/srcset and CSS image references when remote images are off', () => {
    render(
      <MailHtmlSandbox
        showRemoteImages={false}
        html={`<div>
          <img src="https://tracker.example/pixel" srcset="https://tracker.example/a.png 1x, https://tracker.example/b.png 2x" />
          <div style="color: red; background-image: url('https://tracker.example/bg.png')">styled</div>
          <style>.x { background: url(https://tracker.example/css.png); }</style>
        </div>`}
      />,
    );

    const doc = getSrcDoc();
    expect(doc).not.toContain('https://tracker.example');
    expect(doc).not.toMatch(/\s srcset=/);
    expect(doc).toContain('data-blocked-src');
    expect(doc).toContain('data-blocked-srcset');
    expect(doc).toContain('data-blocked-css');
  });

  it('keeps inline cid/data image src values while blocking remote references', () => {
    render(
      <MailHtmlSandbox
        showRemoteImages={false}
        html={`<img src="cid:inline-image" /><img src="data:image/png;base64,AAAA" />`}
      />,
    );

    const doc = getSrcDoc();
    expect(doc).toContain('src="cid:inline-image"');
    expect(doc).toContain('src="data:image/png;base64,AAAA"');
  });

  it('uses a nonce-only script CSP and fail-closed image CSP when remote images are off', () => {
    render(<MailHtmlSandbox showRemoteImages={false} html="<p>hello</p>" />);

    const doc = getSrcDoc();
    expect(doc).toContain('Content-Security-Policy');
    expect(doc).toContain("script-src 'nonce-");
    expect(doc).not.toContain("script-src 'unsafe-inline'");
    expect(doc).toContain('img-src data: cid:');
    expect(doc).toContain("connect-src 'none'");
    expect(screen.getByTitle('mail-html-sandbox')).toHaveAttribute(
      'sandbox',
      'allow-popups allow-popups-to-escape-sandbox allow-scripts',
    );
  });

  it('permits https image sources in CSP and markup only after the user enables remote images', () => {
    render(
      <MailHtmlSandbox
        showRemoteImages
        html={'<img src="https://cdn.example/image.png" />'}
      />,
    );

    const doc = getSrcDoc();
    expect(doc).toContain('img-src data: cid: https: http:');
    expect(doc).toContain('src="https://cdn.example/image.png"');
  });
});
