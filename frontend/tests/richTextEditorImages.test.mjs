import assert from 'node:assert/strict'
import test from 'node:test'
import { installBrowserGlobals, loadVueComponent } from './helpers/vueComponent.mjs'

installBrowserGlobals()
const { component: richTextEditor, descriptor } = await loadVueComponent(
  new URL('../src/components/RichTextEditor.vue', import.meta.url),
  'rich-text-editor-image-test',
)

function createEditorHarness() {
  const editor = document.createElement('div')
  editor.innerHTML = '<p><img src="/image.png" width="600" height="400"> text</p>'
  document.body.append(editor)

  const updates = []
  const instance = {
    ...richTextEditor.data(),
    $refs: { editorEl: editor },
    $emit: (_event, value) => updates.push(value),
  }

  for (const [name, method] of Object.entries(richTextEditor.methods)) {
    instance[name] = method.bind(instance)
  }
  instance.refreshTableContext = () => {}

  return { editor, image: editor.querySelector('img'), instance, updates }
}

test('text insertion replaces the saved rich-text selection and emits updated HTML', () => {
  const { editor, instance, updates } = createEditorHarness()
  editor.innerHTML = '<p>Hello world</p>'
  const text = editor.querySelector('p').firstChild
  const range = document.createRange()
  range.setStart(text, 6)
  range.setEnd(text, 11)
  const selection = window.getSelection()
  selection.removeAllRanges()
  selection.addRange(range)
  instance.saveSelection()

  assert.equal(instance.getSelectedText(), 'world')
  assert.equal(instance.insertTextAtSelection('{{customer_name}}'), true)
  assert.equal(editor.textContent, 'Hello {{customer_name}}')
  assert.match(updates.at(-1), /\{\{customer_name\}\}/)
})

test('external editor HTML is sanitized before it becomes editable', () => {
  const { editor, instance } = createEditorHarness()
  instance.setContent(
    '<p class="safe" style="text-align:center"><strong>Keep me</strong></p>' +
    '<div class="sd-snippet-ref" data-snippet-id="42" contenteditable="false">Snippet</div>' +
    '<img src="/safe.png" alt="Safe" onerror="window.__xss = true">' +
    '<a href="javascript:window.__xss = true">unsafe link</a>' +
    '<svg onload="window.__xss = true"><script>window.__xss = true</script></svg>'
  )

  assert.equal(editor.querySelector('strong')?.textContent, 'Keep me')
  assert.equal(editor.querySelector('p')?.className, 'safe')
  assert.match(editor.querySelector('p')?.getAttribute('style') || '', /text-align:\s*center/)
  assert.equal(editor.querySelector('.sd-snippet-ref')?.getAttribute('contenteditable'), 'false')
  assert.equal(editor.querySelector('.sd-snippet-ref')?.dataset.snippetId, '42')
  assert.equal(editor.querySelector('img')?.getAttribute('alt'), 'Safe')
  assert.equal(editor.querySelector('img')?.hasAttribute('onerror'), false)
  assert.equal(editor.querySelector('a')?.hasAttribute('href'), false)
  assert.equal(editor.querySelector('svg'), null)
  assert.equal(window.__xss, undefined)
})

test('selected images retain size, alignment, and wrapping choices in emitted HTML', () => {
  const { editor, image, instance, updates } = createEditorHarness()

  instance.onEditorClick({ target: image })
  assert.equal(instance.imageContext.selected, true)

  instance.applyImageOption('size', 'full')
  assert.equal(image.style.width, '100%')
  assert.equal(image.dataset.sdImageSize, 'full')
  assert.equal(instance.imageContext.wrapping, 'none')

  instance.applyImageOption('size', 'original')
  assert.equal(image.style.width, '')
  assert.equal(image.getAttribute('width'), null)
  assert.equal(image.getAttribute('height'), null)

  instance.applyImageOption('alignment', 'center')
  assert.equal(image.style.marginLeft, 'auto')
  assert.equal(image.style.marginRight, 'auto')
  assert.equal(image.dataset.sdImageAlignment, 'center')

  instance.applyImageOption('wrapping', 'text-left')
  assert.equal(image.style.float, 'right')
  assert.equal(image.dataset.sdImageWrapping, 'text-left')

  instance.applyImageOption('wrapping', 'text-right')
  assert.equal(image.style.float, 'left')
  assert.equal(image.dataset.sdImageWrapping, 'text-right')

  instance.applyImageOption('wrapping', 'watermark')
  assert.equal(image.style.position, 'absolute')
  assert.equal(image.style.zIndex, '-1')
  assert.equal(image.style.opacity, '0.18')
  assert.equal(image.dataset.sdImageWrapping, 'watermark')

  instance.applyImageOption('alignment', 'center')
  assert.equal(instance.imageContext.alignment, 'center')
  assert.equal(image.style.left, '50%')
  assert.equal(image.style.transform, 'translateX(-50%)')

  instance.applyImageOption('alignment', 'right')
  assert.equal(instance.imageContext.alignment, 'right')
  assert.equal(image.style.left, '100%')
  assert.equal(image.style.transform, 'translateX(-100%)')

  instance.applyImageOption('alignment', 'left')
  assert.equal(image.style.left, '0px')
  assert.equal(image.style.transform, '')

  instance.applyImageOption('size', 'full')
  assert.equal(instance.imageContext.wrapping, 'watermark')
  assert.equal(image.style.width, '100%')

  instance.applyImageOption('size', 'original')
  assert.equal(instance.imageContext.wrapping, 'watermark')
  assert.equal(image.style.width, '')

  instance.applyImageOption('wrapping', 'none')
  assert.equal(image.style.float, '')
  assert.equal(image.style.position, '')
  assert.doesNotMatch(image.getAttribute('style'), /float/)
  assert.equal(image.dataset.sdImageWrapping, 'none')
  assert.match(updates.at(-1), /data-sd-image-size="original"/)
  assert.match(updates.at(-1), /data-sd-image-alignment="left"/)
  assert.match(updates.at(-1), /data-sd-image-wrapping="none"/)
  assert.equal(editor.querySelector('img'), image)
})

test('image size presets persist percentage widths in emitted HTML', () => {
  const { image, instance, updates } = createEditorHarness()

  instance.onEditorClick({ target: image })
  for (const size of ['25%', '50%', '75%']) {
    instance.applyImageOption('size', size)
    assert.equal(image.style.width, size)
    assert.equal(image.style.height, 'auto')
    assert.equal(image.dataset.sdImageSize, size)
    assert.match(updates.at(-1), new RegExp(`data-sd-image-size="${size}"`))
  }
})

test('image sizing distinguishes content width from original image width', () => {
  const { image, instance, updates } = createEditorHarness()
  Object.defineProperty(image, 'naturalWidth', { configurable: true, value: 1280 })

  instance.onEditorClick({ target: image })
  instance.applyImageOption('size', '50%')
  assert.equal(image.style.width, '50%')
  assert.equal(image.dataset.sdImageSize, '50%')

  instance.applyImageOption('size', 'intrinsic-25%')
  assert.equal(image.style.width, '320px')
  assert.equal(image.dataset.sdImageSize, 'intrinsic-25%')
  assert.equal(image.style.maxWidth, '100%')
  assert.equal(image.style.height, 'auto')
  assert.match(updates.at(-1), /data-sd-image-size="intrinsic-25%"/)

  instance.applyImageOption('size', 'full')
  assert.equal(image.style.width, '100%')
  assert.equal(image.dataset.sdImageSize, 'full')

  instance.applyImageOption('size', 'original')
  assert.equal(image.style.width, '1280px')
  assert.equal(image.dataset.sdImageSize, 'original')
  assert.match(updates.at(-1), /style="[^"]*width: 1280px/)
})

test('selected image alt text can be added, edited, cleared, and persisted', () => {
  const { editor, image, instance, updates } = createEditorHarness()
  image.setAttribute('alt', 'Original description')
  const secondImage = document.createElement('img')
  secondImage.src = '/second-image.png'
  secondImage.alt = 'Second image'
  editor.append(secondImage)

  instance.onEditorClick({ target: image })
  assert.equal(instance.imageContext.altText, 'Original description')

  const updatedAltText = 'A "quoted" description & details'
  instance.applyImageAltText(updatedAltText)
  assert.equal(image.getAttribute('alt'), updatedAltText)
  assert.equal(instance.imageContext.altText, updatedAltText)
  assert.match(updates.at(-1), /alt="A &quot;quoted&quot; description &amp; details"/)

  instance.onEditorClick({ target: secondImage })
  assert.equal(instance.imageContext.altText, 'Second image')
  instance.applyImageAltText('')
  assert.equal(secondImage.getAttribute('alt'), '')
  assert.match(updates.at(-1), /alt=""/)

  instance.onEditorClick({ target: image })
  instance.applyImageAltText('Edited description')
  assert.equal(image.getAttribute('alt'), 'Edited description')
  assert.match(updates.at(-1), /alt="Edited description"/)
})

test('drag resizing stores a custom width and maintains image aspect ratio', () => {
  const { image, instance, updates } = createEditorHarness()
  const parent = image.parentElement
  Object.defineProperty(parent, 'clientWidth', { configurable: true, value: 400 })
  image.getBoundingClientRect = () => ({ width: 200, height: 100, right: 200, bottom: 100 })

  instance.onEditorClick({ target: image })
  instance.startImageResize({ clientX: 200, clientY: 100 })
  instance.onImageResizeMove({ clientX: 240, clientY: 120 })

  assert.equal(image.style.width, '240px')
  assert.equal(image.style.height, 'auto')
  assert.equal(image.dataset.sdImageSize, 'custom')
  instance.finishImageResize()
  assert.match(updates.at(-1), /data-sd-image-size="custom"/)
  assert.match(updates.at(-1), /width: 240px/)
})

test('image formatting menus visually distinguish the active option', () => {
  const styles = descriptor.styles.map((style) => style.content).join('\n')

  assert.match(styles, /\.rte-toolbar \.dropdown-item\[aria-pressed="true"\]\s*{[^}]*background:/s)
  assert.match(styles, /\.rte-toolbar \.dropdown-item\[aria-pressed="true"\]\s*{[^}]*font-weight:\s*600/s)
})