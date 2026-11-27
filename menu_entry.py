# SPDX-License-Identifier: GPL-3.0-only
# AyuGhost settings integration, modified 2026-11-15.
# See LICENSE and NOTICE for attribution.
"""Native SettingsActivity/UItem integration used by the current main Settings tab."""
from collections import OrderedDict
import os
from java import jclass
from base_plugin import MethodHook
from hook_utils import get_private_field

ROW_ID=1096378184


def collection_items(items):
    """Java ArrayList in this SDK has size/get but no Python iterator."""
    if hasattr(items,'size') and hasattr(items,'get'):
        return [items.get(index) for index in range(int(items.size()))]
    return list(items)


def insertion_index(items):
    """Place directly below exteraGram Preferences; never add to search results."""
    for index,item in enumerate(items):
        if 'extera' in str(getattr(item,'text','') or '').casefold():
            # Preserve the native section spacer after our new row.
            return index+1
    # Account is the first standard settings entry, immediately below preferences.
    for index,item in enumerate(items):
        if int(getattr(item,'id',0))==1:return index
    return None


class RowHook(MethodHook):
    def __init__(self,owner,fn,after=False):
        super().__init__();self.owner=owner;self.fn=fn;self.after=after
    def apply(self,p):
        if not self.owner.active:return
        try:self.fn(p)
        except Exception as e:self.owner.error(str(e))
    def before_hooked_method(self,p):
        if not self.after:self.apply(p)
    def after_hooked_method(self,p):
        if self.after:self.apply(p)


class SettingsEntry:
    def __init__(self,plugin):
        self.p=plugin;self.active=True;self.handles=[];self.callbacks=[]
        self.adapters=OrderedDict();self.last_error=None;self.inserted=False;self.ghost_drawable=None
    def error(self,text):
        if text!=self.last_error:self.last_error=text;self.p.log('AyuGhost settings row: '+text)
    def start(self):
        # Use the actual Settings tab and its standard gradient-icon factory.
        self.screen=jclass('org.telegram.ui.SettingsActivity')
        self.factory=jclass('org.telegram.ui.SettingsActivity$SettingCell$Factory')
        self.colors=jclass('org.telegram.ui.Components.IconBackgroundColors').PURPLE
        self.icon=jclass('org.telegram.messenger.R$drawable').ghost
        self.System=jclass('java.lang.System');self.WeakReference=jclass('java.lang.ref.WeakReference')
        methods=list(self.screen.getClass().getDeclaredMethods())
        specs=[('fillItems',2,self.fill,True),('onClick',5,self.click,False)]
        targets=[]
        for name,count,fn,after in specs:
            matches=[m for m in methods if str(m.getName())==name and len(m.getParameterTypes())==count]
            if not matches:raise RuntimeError('SettingsActivity method missing: '+name)
            targets.extend((m,fn,after) for m in matches)
        # Bind only our custom row after the client's native cell setup.
        for method in self.factory.getClass().getDeclaredMethods():
            if str(method.getName())=='bindView' and len(method.getParameterTypes())==5:
                targets.append((method,self.decorate,True))
        try:
            for method,fn,after in targets:
                method.setAccessible(True);hook=RowHook(self,fn,after)
                handle=self.p.hook_method(method,hook)
                if handle is None:raise RuntimeError('Settings hook not installed')
                self.handles.append(handle);self.callbacks.append(hook)
        except Exception:
            self.stop();raise
    def fill(self,p):
        if p.hasThrowable():return
        search=get_private_field(p.thisObject,'searchItem')
        if search is not None and search.isSearchFieldVisible2():return
        items=p.args[0]
        existing=collection_items(items)
        if any(int(getattr(item,'id',0))==ROW_ID for item in existing):return
        at=insertion_index(existing)
        if at is None:return
        row=self.factory.of(ROW_ID,int(self.colors.top),int(self.colors.bottom),int(self.icon),'AyuGhost')
        items.add(int(at),row)
        self.inserted=True;self.last_error=None
        adapter=p.args[1]
        if adapter is not None:
            self.adapters[int(self.System.identityHashCode(adapter))]=self.WeakReference(adapter)
            while len(self.adapters)>8:self.adapters.popitem(last=False)
    def make_ghost_drawable(self,context):
        if self.ghost_drawable is not None:return self.ghost_drawable
        # Transparent glyph only; the native cell draws its gradient background.
        path=os.path.join(os.path.dirname(__file__),'assets','settings_ghost.png')
        bitmap=jclass('android.graphics.BitmapFactory').decodeFile(path)
        if bitmap is None:raise RuntimeError('Settings ghost asset could not be decoded')
        self.ghost_drawable=jclass('android.graphics.drawable.BitmapDrawable')(context.getResources(),bitmap)
        self.ghost_drawable.setFilterBitmap(True)
        return self.ghost_drawable
    def decorate(self,p):
        if p.hasThrowable():return
        item=p.args[1]
        if item is None:return
        cell=p.args[0];icon=get_private_field(cell,'iconView')
        if icon is None:return
        ours=int(getattr(item,'id',0))==ROW_ID
        # Transform the ImageView itself, independently of bitmap density,
        # intrinsic size and client ImageView scaling. Background is its parent.
        scale=0.68 if ours else 1.0
        icon.setScaleX(scale);icon.setScaleY(scale)
        # Native cells are recycled; restore the standard scale for other rows.
        if ours:icon.setImageDrawable(self.make_ghost_drawable(cell.getContext()))
    def click(self,p):
        item=p.args[0]
        if item is not None and int(getattr(item,'id',0))==ROW_ID:
            p.setResult(None)
            self.p.open_settings(p.thisObject)
    def stop(self):
        self.active=False
        for handle in reversed(self.handles):
            try:self.p.unhook_method(handle)
            except Exception as e:self.error(str(e))
        self.handles.clear();self.callbacks.clear()
        for ref in list(self.adapters.values()):
            adapter=ref.get()
            if adapter is not None:
                try:adapter.update(False)
                except Exception as e:self.error(str(e))
        self.adapters.clear();self.ghost_drawable=None
