import { test } from 'node:test';
import assert from 'node:assert/strict';
import { shout, slug } from './index.js';

test('shout', () => assert.equal(shout('hi'), 'HI!'));
test('slug', () => assert.equal(slug(' Hello World '), 'hello-world'));
