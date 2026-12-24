import path from 'node:path'
import {fileURLToPath} from 'node:url'
import {createRequire} from 'node:module'
import {readFile, writeFile, mkdir} from 'node:fs/promises'
import {build} from 'esbuild'

const here = path.dirname(fileURLToPath(import.meta.url))
const frontend = path.resolve(here, '../resume-matcher/apps/frontend')
const output = path.join(here, 'dist')
const require = createRequire(path.join(frontend, 'package.json'))
await mkdir(output, {recursive:true})
// Compile the actual upstream print route. Its fetch is served in memory by
// Playwright, avoiding a second always-running web app or shared applicant DB.
await build({
  absWorkingDir: frontend, outdir: output, entryNames:'print', assetNames:'assets/[name]-[hash]',
  bundle:true, minify:true, jsx:'automatic', target:'chrome124',
  plugins:[{name:'upstream-base-tokens',setup(build) {
    // The upstream stylesheet imports this selector into the base CSS module.
    // Inline before esbuild assigns local class names, preserving its scope.
    build.onLoad({filter:/_base\.module\.css$/},async ({path:source}) => {
      const css = await readFile(source,'utf8')
      const tokens = await readFile(path.join(path.dirname(source),'_tokens.css'),'utf8')
      return {contents:css.replace("@import './_tokens.css';",tokens),loader:'local-css',
              resolveDir:path.dirname(source)}
    })
  }}],
  define:{'process.env.NODE_ENV':'"production"','process.env.BACKEND_ORIGIN':'""',
          'process.env.NEXT_PUBLIC_API_URL':'""','process.env.NEXT_PUBLIC_REQUEST_TIMEOUT_MS':'""'},
  loader:{'.module.css':'local-css','.woff':'file','.woff2':'file'},
  stdin:{resolveDir:frontend,loader:'tsx',contents:`
    import {createRoot} from 'react-dom/client'
    import {flushSync} from 'react-dom'
    import PrintPage from '@/app/print/resumes/[id]/page'
    window.drawResume = async function(template,lang) {
      const tree = await PrintPage({params:Promise.resolve({id:'review'}),searchParams:Promise.resolve({template,lang})})
      const root = createRoot(document.getElementById('resume'))
      flushSync(() => root.render(tree))
    }
  `},
})
const globals = path.join(frontend, 'app/(default)/css/globals.css')
const styles = await require('postcss')([
  require('@tailwindcss/postcss')({base:frontend}),
]).process(await readFile(globals,'utf8'),{from:globals})
await writeFile(path.join(output,'globals.css'), styles.css)
