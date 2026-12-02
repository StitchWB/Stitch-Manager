import { describe, expect, it } from '@jest/globals';
import * as fs from 'fs';
import * as path from 'path';

const appSource = fs.readFileSync(path.resolve(__dirname, '../App.tsx'), 'utf-8');

describe('App section route guards', () => {
  it.each([
    ['/scenarios', 'section.scenarios', 'Scenarios'],
    ['/tools', 'section.tools', 'Tools'],
  ])('wraps direct %s navigation in SectionRoute for %s', (routePath, permission, component) => {
    const pattern = new RegExp(
      `<Route\\s+path="${routePath.replace('/', '\\/')}"\\s+element=\\{<SectionRoute\\s+section="${permission}"><${component}\\s*/></SectionRoute>\\}\\s*/>`,
    );
    expect(appSource).toMatch(pattern);
  });
});
