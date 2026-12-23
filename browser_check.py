"""Optional browser test. Run against a fresh, disposable server only."""
import os
import sys
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=os.getenv('CHROME_PATH'),headless=True)
    page = browser.new_page(viewport={'width':1380,'height':900})
    page.set_default_timeout(4000)
    errors = []
    page.on("pageerror",lambda exc: errors.append(str(exc)))
    page.goto(sys.argv[1])
    def click(name):
        page.get_by_role('button',name=name,exact=True).first.click()
    def scenario(name):
        click('New run')
        page.select_option('#scenario', name)
        if name=='custom':
            for field in ('orders','customers'):
                page.set_input_files('#'+field,'examples/'+field+'.csv')
        click('Run inspection')
        page.locator('dialog').wait_for(state='hidden')
    page.get_by_text('$4,000,000',exact=True).wait_for()
    if os.getenv('SCREENSHOT'):
        page.screenshot(path=os.environ['SCREENSHOT'])
    click('Samples')
    page.get_by_text('ORD-009').wait_for()
    click('Lineage')
    click('Approve & replay')
    click('Confirm approval')
    with page.expect_download() as download:
        page.get_by_text('Download CSV',exact=True).click()
    assert len(download.value.path().read_text().splitlines())==13
    click('Original')
    click('Audit log')
    click('Run history')
    scenario('balanced')
    page.get_by_text('The totals match, but the orders do not').wait_for()
    assert not page.locator('[data-action="approve"]').count()
    assert not page.locator('a[href$="/export"]').count()
    click('See affected orders')
    for order in ('ORD-001', 'ORD-002', 'ORD-007', 'ORD-008'):
        page.get_by_text(order,exact=True).wait_for()
    scenario('missing')
    assert not page.locator('[data-action="approve"]').count()
    scenario('custom')
    click('Reject')
    click('Confirm rejection')
    page.locator('dialog').wait_for(state='hidden')
    assert not page.locator('a[download]').count()
    page.set_viewport_size({'width':390,'height':844})
    scenario('duplicate')
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    assert not errors, errors
    print("Browser workflows passed")
    browser.close()
