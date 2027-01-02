import { expect, test } from 'claude-code/testing'
import { briefFor, codersOf, makesText, studiosOf, studioStates, wall, wants } from '../antigravity/ui-src/studio.ts'

const file = (path: string, kind = 'image', bytes = 10) => ({ id: path, kind, mime: '', name: path.split('/').pop(), path, bytes }) as any
const run = (id: string, started_at: number, media: any[], o: Record<string, unknown> = {}) =>
  ({ id, engine: 'grok-studio', cwd: '/film', started_at, media, usage: {}, ...o }) as any

test('the wall shows the newest run first and the newest file of a run first', () => {
  const got = wall([run('old', 1, [file('/film/a.png')]), run('new', 2, [file('/film/b.png'), file('/film/c.mp4', 'video')])])
  expect(got.map(w => w.item.name)).toEqual(['c.mp4', 'b.png', 'a.png'])
})

test('a maker that copies its picture into the folder shows it once, and one that saved elsewhere is not hidden', () => {
  const copied = run('r', 1, [file('/home/me/.codex/x.png'), file('/film/poster.png')])
  expect(wall([copied]).map(w => w.item.path)).toEqual(['/film/poster.png'])
  expect(wall([run('r', 1, [file('/home/me/.codex/x.png')])]).length).toBe(1)
  // a neighbour folder that starts with the same letters is not the working folder
  expect(wall([run('r', 1, [file('/film-old/x.png'), file('/film/y.png')])]).map(w => w.item.name)).toEqual(['y.png'])
})

test('a file two runs report is shown once, and the kind buttons filter', () => {
  const both = [run('a', 1, [file('/film/p.png'), file('/film/m.glb', 'model')]), run('b', 2, [file('/film/p.png')])]
  expect(wall(both).length).toBe(2)
  expect(wall(both, '3d').map(w => w.item.name)).toEqual(['m.glb'])
  expect(wall(both, 'video')).toEqual([])
  expect(wall([run('none', 1, undefined as any)])).toEqual([])
})

test('studios and coding agents are told apart, with what each makes in plain words', () => {
  const grok = { id: 'grok', name: 'Grok', makes: ['image', 'video'] } as any
  const studio = { ...grok, id: 'grok-studio', studio: true }
  expect(codersOf([grok, studio])).toEqual([grok])
  expect(studiosOf([grok, studio])).toEqual([studio])
  expect(makesText(studio)).toBe('pictures and video')
  expect(makesText({ makes: ['image', 'video', '3d'] })).toBe('pictures, video and 3D')
  expect(wants(studio, 'video')).toBe(true)
  expect(wants({ ...studio, makes: ['image'] }, 'video')).toBe(false)
})

test('with several studios each gets a file name of its own; one studio gets the words as typed', () => {
  const studio = { id: 'codex-studio' } as any
  expect(briefFor(studio, 'a boat', false)).toBe('a boat')
  expect(briefFor(studio, 'a boat', true)).toContain('"codex-"')
})

test('a copy inside the folder and an agent\'s own check frames stay off the wall', () => {
  const muse = run('m', 1, [file('/film/generated_images/call_1.jpg', 'image', 407), file('/film/3-pictures/muse.jpg', 'image', 407)])
  expect(wall([muse]).map(w => w.item.path)).toEqual(['/film/3-pictures/muse.jpg'])
  const grok = run('g', 1, [file('/film/4-clips/shot.mp4', 'video', 9), file('/film/.tmp-check/t0.jpg', 'image', 1), file('/tmp/f.jpg', 'image', 2)])
  expect(wall([grok]).map(w => w.item.name)).toEqual(['shot.mp4'])
  // two different pictures stay two, and a file name that starts with a dot-free folder is not a scrap
  expect(wall([run('a', 1, [file('/film/a.png', 'image', 5), file('/film/b.png', 'image', 6)])]).length).toBe(2)
})

test('a studio that waits for an answer is shown as waiting, never as one that made nothing', () => {
  const ids = new Set(['grok-studio'])
  const s = studioStates([
    run('ask', 1, [], { status: 'running', pending: [{ id: 'p', title: 'run cp' }] }),
    run('asked-idle', 1, [], { status: 'idle', pending: [{ id: 'p' }] }),
    run('work', 1, [], { status: 'running' }), run('start', 1, [], { status: 'starting' }),
    run('none', 1, [], { status: 'idle' }), run('failed', 1, [], { status: 'error' }),
    run('made', 1, [file('/film/a.png')], { status: 'idle' }), run('old', 1, [], { status: 'done', archived: true }),
    run('coder', 1, [], { status: 'idle', engine: 'codex' }),
  ], ids)
  expect(s.waiting.map(r => r.id)).toEqual(['ask', 'asked-idle'])
  expect(s.busy.map(r => r.id)).toEqual(['work', 'start'])
  expect(s.empty.map(r => r.id)).toEqual(['none', 'failed'])
})
