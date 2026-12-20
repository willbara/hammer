import os
os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
from PySide6.QtCore import Qt,QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from app import Hammer,PAGES
from library import Library,ORDER,RULES,DB,dump,NEXUS
from pages import entries,edited
from online import choose_file,parse_link
from thumbs import source
import storage
import manifest

class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.game=self.root/"Darktide"
        self.mods=self.game/"mods"
        self.data=self.root/"data"
        self.cfg=self.root/"config"
        (self.game/"binaries").mkdir(parents=True)
        (self.game/"binaries/Darktide.exe").touch()
        for n in ['base','dmf','First','Second','Third']:
            (self.mods/n).mkdir(parents=True)
            (self.mods/n/(n+'.mod')).write_text('return {\n version = "1.0",\n}\n')
        self.order=self.mods/ORDER
        self.order.write_bytes(b'-- my order\r\nFirst\r\n-- Second\r\nThird\r\n')
        dump(self.cfg/'settings.json',dict(game=str(self.game),data=str(self.data),thumbnails=False))
        dump(self.data/DB,dict(mod_database=[dict(folder='First',name={'en':'First Mod'},url=NEXUS+'123')]))
        dump(self.data/RULES,dict(mandatory_order=[],obsolete_mods=['Second'],dependencies=[dict(required='Second',dependents=['First'],url='')],load_order=[dict(before='Third',after=['Second'])],incompatible_pairs=[dict(mod1='First',mod2='Third')]))
        self.l=Library(self.cfg)
    def archive(self,files):
        f=self.root/'test.zip'
        with zipfile.ZipFile(f,'w') as z:
            for n,s in files.items():z.writestr(n,s)
        storage.extract(f,self.root/'dest')
        return self.root/'dest'
    def test_order(self):
        self.assertEqual(self.l.enabled,{'First','Third'})
        self.assertEqual(self.l.order,['First','Second','Third'])
        self.assertEqual({i.kind for i in self.l.issues()},{'Conflict','Obsolete','Dependency'})
        self.l.enabled.add('Second')
        self.l.order=self.l.sorted_order()
        self.assertEqual(self.l.order,['Third','Second','First'])
        original=self.order.read_bytes()
        self.l.apply()
        self.assertEqual(self.order.read_bytes(),b'-- my order\r\nThird\r\nSecond\r\nFirst\r\n')
        self.assertEqual(next((self.cfg/'orders').glob('*')).read_bytes(),original)
    def test_invalid_order(self):
        self.order.write_text('First\nFirst\nDMF\nbase\nMissing\n-- Second\n')
        self.l.scan()
        self.assertEqual(self.l.order,['First','Second','Third'])
        self.assertIn("Missing",[i.kind for i in self.l.issues()])
        self.l.apply()
        self.assertEqual(self.order.read_text(),'First\n-- Second\n-- Third\n')
    def test_stale(self):
        self.order.write_text("New order")
        with self.assertRaises(ValueError):self.l.apply()
        self.assertEqual(self.order.read_text(),"New order")
    def test_cycle(self):
        self.l.rules['load_order'].append(dict(before='First',after=['Third']))
        with self.assertRaises(ValueError):self.l.sorted_order()
    def test_traversal(self):
        with self.assertRaises(ValueError):self.archive({'../outside':'bad'})
        self.assertFalse((self.root/'outside').exists())
    def test_link(self):
        (self.mods/'First'/'link').symlink_to(self.order)
        with self.assertRaises(ValueError):storage.backup(self.l)
    def test_install_restore(self):
        before=self.order.read_bytes()
        root=self.archive({'outer/mods/Archive-1-2/NewMod.mod':'new','outer/mods/Archive-1-2/scripts/a.lua':'y','outer/mods/Second/Second.mod':'updated'})
        plan=storage.Plan();plan.add(root);plan.install(self.l)
        self.assertIn('NewMod',self.l.enabled)
        self.assertNotIn('Second',self.l.enabled)
        self.assertEqual((self.mods/'Second/Second.mod').read_text(),'updated')
        self.assertEqual((self.mods/'NewMod/scripts/a.lua').read_text(),'y')
        f=next((self.cfg/'backups').glob('*.zip'))
        storage.restore(self.l,f,'Second')
        self.assertIn('NewMod',self.l.order)
        self.assertIn('version',(self.mods/'Second/Second.mod').read_text())
        storage.restore(self.l,f)
        self.assertEqual(self.order.read_bytes(),before)
        self.assertFalse((self.mods/'NewMod').exists())
    def test_rollback(self):
        original=self.order.read_bytes()
        with self.assertRaises(RuntimeError):
            with storage.transaction(self.l,{self.order:b'changed',self.mods/'Second':None}):
                self.assertFalse((self.mods/'Second').exists())
                raise RuntimeError
        self.assertEqual(self.order.read_bytes(),original)
        self.assertTrue((self.mods/'Second').is_dir())
    def test_sevenzip(self):
        if not shutil.which("7z"):self.skipTest('7z not installed')
        import subprocess
        file=self.root/'mods.7z'
        subprocess.run(["7z","a",str(file),"First"],cwd=self.mods,stdout=subprocess.DEVNULL,check=True)
        storage.extract(file,self.root/'seven')
        self.assertTrue((self.root/'seven/First/First.mod').exists())
    def test_settings(self):
        text='mods_settings = {\r\n First = {\r\n a = true\r\n b = "a"\r\n }\r\n Second = {\r\n a = true\r\n }\r\n}\r\n'
        self.assertEqual(len(list(entries(text,'First'))),2)
        self.assertEqual(edited(text,{2:'false',6:'false'},'First'),text.replace('true','false',1))
        with self.assertRaises(ValueError):edited(text,{2:'1'})
    def test_manifest(self):
        s='return {\n load_after = { "A", },\n run = function() end,\n}\n'
        self.assertEqual(manifest.parse(s),{'load_after':['A']})
        out=manifest.update(s,dict(require=['Foo'],load_after=['B']))
        self.assertEqual(manifest.parse(out),dict(require=['Foo'],load_after=['B']))
        self.assertIn('run = function() end',out)
    def test_nexus(self):
        self.assertEqual(parse_link('nxm://warhammer40kdarktide/mods/2/files/3?key=abc&expires=123&user_id=55'),(2,3,dict(key='abc',expires='123')))
        with self.assertRaises(ValueError):parse_link('nxm://other/mods/2/files/3')
        files=[dict(category_id=1,name='Main',file_name='main.zip'),dict(category_id=1,name='Alternative',file_name='alt.zip')]
        self.assertIsNone(choose_file(files,''))
        self.assertEqual(choose_file(files,'main'),files[0])
        self.assertFalse(source({'url':'','nexus_picture_url':'https://staticdelivery.nexusmods.com/mods/4943/foo.jpg'}))
    def window(self):
        w=Hammer(self.cfg);w.show();self.app.processEvents()
        def done():
            w.lib.scan();w.close();self.app.processEvents()
        self.addCleanup(done)
        return w
    def test_pages(self):
        w=self.window()
        for name,_ in PAGES:
            w.go(name);self.app.processEvents()
        w.change_accent('#bd94fb')
        self.assertEqual(Library(self.cfg).config['accent'],'#bd94fb')
        w.go('Installed');w.set_layout('list')
        w.search.setText('first')
        QTest.qWait(175)
        self.assertEqual(w.visible,['First'])
        w.select_mode();w.select_all()
        self.assertEqual(w.selection,{'First'})
    def test_click_toggle(self):
        w=self.window()
        c=w.cards[0]
        QTest.mouseClick(c,Qt.LeftButton,pos=QPoint(c.width()-32,c.height()-23))
        self.assertTrue(w.lib.dirty)
        self.assertFalse('First' in w.lib.enabled)
        self.assertTrue(w.apply())
        self.assertNotIn('First',Library(self.cfg).enabled)
    def test_move(self):
        w=self.window();w.go("Load order")
        w.orderlist.item(1).setSelected(True);w.orderlist.item(2).setSelected(True)
        w.move_selected("Top")
        self.assertEqual(w.lib.order,['Second','Third','First'])
        self.assertTrue(w.lib.dirty)
        w.undo();self.assertFalse(w.lib.dirty)
    def test_download_mock(self):
        w=self.window();w.api_key="fake"
        with patch('online.api',return_value={"files":[dict(version="1.5",category_id=1,uploaded_timestamp=500,file_id=10)]}):
            w.check_updates(['First'])
            for _ in range(100):
                QTest.qWait(15)
                if not w.job:break
            self.assertEqual(w.page,'Updates')
            self.assertTrue(w.lib.update('First'))
    def test_profile_switch(self):
        w=self.window();p=w.profile_path("Other")
        storage.pack(w.lib,p)
        storage.Plan().install(w.lib,remove={'First'})
        with patch.object(w,'confirm',return_value=True):w.switch(p)
        self.assertIn('First',w.lib.folders)
        self.assertTrue(w.profile_path("Default").exists())
