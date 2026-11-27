# SPDX-License-Identifier: GPL-3.0-only
# AyuGhost: modified version, 2026-11-15.
# AyuGhost changes maintained by @internetmodel and @skerbio.
# Original feature basis: re:extera by @bleizix and @shikaatux.
# See LICENSE and NOTICE for licensing and attribution.

"""AyuGhost source port. All plugin logic ships as reviewable Python files."""
import os
import sqlite3
import time
from base_plugin import BasePlugin,MenuItemData,MenuItemType
from java import jclass
from client_utils import get_last_fragment
from ui.settings import Text,Header,Divider,Switch,Selector,Input,EditText
from ui.alert import AlertDialogBuilder
from policy import DEFAULTS
from storage import Archive
from native import Native,field,put,account,dialog,message_id,deserialize,Task

# This preview has its own identity and data copy; it cannot replace the working DEX build.
__id__='ayughost_source_test'
__name__='AyuGhost'
__version__='1.0'
BUILD='AG-20261115-11-VIEW'
__icon__='pfsdpsfdpsdfpfsd_by_fStikBot/2'
LEGACY={'ghostEnabled':'ghost_mode_enabled','hideOnline':'hide_online','immediateOffline':'immediate_offline','hideTyping':'hide_typing','hideReading':'hide_reading','noReadStories':'no_read_stories','readOnInteract':'read_on_interact','useSchedule':'use_schedule','ghostMenuButton':'add_ghost_to_drawer','sendSilenceValue':'send_silence','saveDeleted':'save_deleted_messages','saveManuallyDeleted':'save_manually_deleted','saveOneTime':'save_one_time_messages','saveEdits':'save_edited_messages','redDeletedMark':'red_mark','translucentDeleted':'translucent_deleted','deletedMark':'custom_prefix','localPremium':'local_premium','noForwards':'no_forward','ignoreFlagSecure':'remove_flag_secure','filtersEnabled':'filters_enabled'}

class Plugin(BasePlugin):
    def __init__(self):
        super().__init__();self.native=None;self.archive=None;self.preferences=None
        self.menu_ids=[];self.last_filters_error=None;self._option_cache={};self.settings_entry=None
    def log_error(self,label,error):self.log('AyuGhost '+label+': '+str(error))
    def option(self,key):
        if key=='deletedMark':
            mark=' '.join(str(self.get_setting(key,'🗑\ufe0e') or '').split())[:32]
            return '🗑\ufe0e' if mark.lower() in ('deleted','🗑','🗑️') else mark
        if key=='redDeletedMark' and self.option('deletedMark')=='🗑\ufe0e':
            return True
        if key not in self._option_cache:self._option_cache[key]=self.get_setting(key,DEFAULTS.get(key))
        return self._option_cache[key]
    def reconfigure_hooks(self):
        if self.native is None or self.archive is None:return
        cells=self.native.cells.copy()
        self.native.stop();self.native=Native(self);self.native.cells.update(cells)
        self.native.start();self.native.redraw_cells()

    def on_plugin_load(self):
        context=jclass('org.telegram.messenger.ApplicationLoader').applicationContext
        self.preferences=context.getSharedPreferences('ayughost',0)
        directory=str(context.getFilesDir().getAbsolutePath())
        # The test port works on a SQLite backup, keeping the working version untouched.
        legacy_path=os.path.join(directory,'ayughost.db')
        self.path=os.path.join(directory,'ayughost_source_test.db')
        if not os.path.exists(self.path) and os.path.isfile(legacy_path):
            src=sqlite3.connect('file:'+legacy_path+'?mode=ro',uri=True)
            dst=sqlite3.connect(self.path)
            try:src.backup(dst)
            finally:dst.close();src.close()
        self.archive=Archive(self.path)
        self.import_legacy_settings()
        self.native=Native(self)
        try:self.native.start();self.add_menus()
        except Exception:
            self.on_plugin_unload();raise
        if self.native.failures:self.log('AyuGhost unavailable hooks: '+'; '.join(self.native.failures))
        try:
            from menu_entry import SettingsEntry
            self.settings_entry=SettingsEntry(self);self.settings_entry.start()
        except Exception as e:
            if self.settings_entry:self.settings_entry.last_error=str(e)
            self.log_error('settings entry',e)
    def import_legacy_settings(self):
        if super().get_setting('source_settings_imported',False):return
        for key,old in LEGACY.items():
            default=DEFAULTS[key]
            if not self.preferences.contains(old):continue
            if isinstance(default,bool):value=self.preferences.getBoolean(old,default)
            elif isinstance(default,int):value=self.preferences.getInt(old,default)
            else:value=str(self.preferences.getString(old,default))
            super().set_setting(key,value,reload_settings=False)
        super().set_setting('source_settings_imported',True,reload_settings=False)
    def on_plugin_unload(self):
        if self.settings_entry:self.settings_entry.stop();self.settings_entry=None
        if self.native:self.native.stop();self.native=None
        for mid in self.menu_ids:
            try:self.remove_menu_item(mid)
            except Exception as e:self.log_error('menu unload',e)
        self.menu_ids=[]
        if self.archive:self.archive.close();self.archive=None
    def get_setting(self,key,default=None):
        if key.startswith('exception:') and self.archive:
            _,which,did=key.split(':');values=self.archive.exception(int(did));return values[int(which)]
        return super().get_setting(key,default)
    def set_setting(self,key,value,reload_settings=False):
        if key.startswith('exception:') and self.archive:
            _,which,did=key.split(':');old=list(self.archive.exception(int(did)));old[int(which)]=int(value)
            self.archive.set_exception(int(did),*old)
            self.reconfigure_hooks();return
        if key=='deletedMark':
            value=' '.join(str(value or '').split())[:32]
            old=str(self.option('deletedMark') or '')
            history=list(super().get_setting('markerHistory',[]) or [])
            if old and old not in history:history.append(old)
            super().set_setting('markerHistory',history[-20:],reload_settings=False)
        super().set_setting(key,value,reload_settings=reload_settings)
        self._option_cache[key]=value
        if key in DEFAULTS and key not in ('deletedMark','redDeletedMark','translucentDeleted'):
            self.reconfigure_hooks()
        if key in ('deletedMark','redDeletedMark','translucentDeleted') and self.native:
            self.native.redraw_cells()
        if key=='filtersText' and self.archive:
            patterns=[x.strip() for x in str(value).splitlines() if x.strip()]
            Pattern=jclass('java.util.regex.Pattern')
            try:
                for pattern in patterns:Pattern.compile(pattern)
            except Exception as e:
                self.last_filters_error=str(e);self.notice('Ошибка фильтра',str(e));return
            self.last_filters_error=None;self.archive.set_filters(patterns)
            if self.native:self.native.refresh_filters()
        if key=='ghostEnabled' and value and self.option('immediateOffline') and self.native:
            r=jclass('org.telegram.tgnet.tl.TL_account$updateStatus')();r.offline=True
            self.native.send_request(account(),r)
    def create_settings(self):
        return [Header(text='AyuGhost 1.0'),
                Text(text='Режим призрака',subtext='Онлайн, прочтения, набор текста и исключения',icon='ghost',create_sub_fragment=self.ghost_settings),
                Text(text='Архив сообщений',subtext='Удалённые, история правок и исчезающие медиа',icon='menu_hide_gift',create_sub_fragment=self.archive_settings),
                Text(text='Инструменты и фильтры',subtext='Фильтры, локальное скрытие, пересылка и диагностика',icon='msg_list',create_sub_fragment=self.tools_settings),
                Text(text='Поддержка',subtext='Сообщить об ошибке или задать вопрос @internetmodel',icon='msg_help',on_click=lambda *args:self.open_support())]
    def switch(self,key,title,description):return Switch(key=key,text=title,subtext=description,default=DEFAULTS[key])
    def ghost_settings(self):
        return [self.switch('ghostEnabled','Режим призрака','Включает выбранные ниже способы скрытия активности.'),
                self.switch('hideOnline','Скрывать онлайн','Вместо статуса «в сети» отправляет статус «не в сети».'),
                self.switch('immediateOffline','Сразу уходить в офлайн','Обновляет статус при включении призрака и после исходящих действий.'),
                self.switch('hideTyping','Скрывать набор текста','Не отправляет индикаторы набора текста и действий в чате.'),
                self.switch('hideReading','Скрывать прочтение','Не отправляет отметки о прочтении сообщений.'),
                self.switch('noReadStories','Скрывать просмотр историй','Не отправляет просмотр историй и увеличение счётчика просмотров.'),
                self.switch('readOnInteract','Читать при взаимодействии','При ответе, реакции или отправке сообщения отмечает чат прочитанным.'),
                self.switch('ghostMenuButton','Кнопка в меню','Показывает переключатель AyuGhost в главном меню и боковой панели.'),
                self.switch('useSchedule','Отправлять через отложенные','Сообщение отправится с небольшой задержкой, которую требует сервер Telegram.'),
                Selector(key='sendSilenceValue',text='Отправка без звука',default=0,items=['Никогда','С режимом призрака','Всегда']),
                Divider(text='Управляет звуковым уведомлением получателю. Не отключает саму доставку.'),
                Text(text='Исключения для чатов',subtext='Отдельные правила прочтения и набора по ID чата.',create_sub_fragment=self.exception_list)]
    def archive_settings(self):
        return [self.switch('saveDeleted','Сохранять удалённые','Не удаляет доступные клиенту сообщения после удаления собеседником.'),
                self.switch('saveManuallyDeleted','Сохранять удалённые мной','Также сохраняет сообщения, которые ты удаляешь сам.'),
                self.switch('saveOneTime','Сохранять исчезающие медиа','Отключает локальные задачи удаления доступных одноразовых медиа.'),
                self.switch('saveEdits','История изменений','Сохраняет предыдущую и новую полученные версии текста.'),
                self.switch('translucentDeleted','Полупрозрачные удалённые','Приглушает сохранённые удалённые сообщения в чате.'),
                Text(text='Метка удаленного сообщения',subtext='Фирменный фиолетовый призрак AyuGhost.'),
                Text(text='Очистить локальный архив',subtext='Удаляет сохранённые сообщения и историю правок после подтверждения.',red=True,on_click=lambda view:self.confirm_clear())]
    def tools_settings(self):
        return [self.switch('filtersEnabled','Фильтры сообщений','Применяет регулярные выражения к тексту входящих сообщений.'),
                Input(key='filtersText',text='Регулярные выражения',default='\n'.join(self.archive.filters) if self.archive else '',subtext='Одно выражение на строку. При ошибке старые правила сохраняются.'),
                Text(text='Локально скрытые пользователи',subtext='Скрытие диалога и сообщений пользователя в группах.',create_sub_fragment=self.hidden_settings),
                self.switch('noForwards','Разрешить действия с контентом','Снимает локальные ограничения меню. Серверные ограничения могут сохраниться.'),
                self.switch('localPremium','Локальный Premium','Меняет интерфейс клиента. Серверную подписку Telegram Premium не выдаёт.'),
                self.switch('ignoreFlagSecure','Разрешить скриншоты','Снимает FLAG_SECURE с окон этого клиента.'),
                Text(text='Диагностика',subtext='Какие перехваты установлены и какие недоступны в этой версии клиента.',on_click=lambda view:self.show_diagnostics()),
                Text(text='Отключить перехваты',subtext='Останавливает функции до повторного включения плагина.',red=True,on_click=lambda view:self.stop_hooks())]
    def selected_dialog(self):
        f=get_last_fragment()
        try:return int(f.getDialogId())
        except Exception:return int(self.get_setting('editDialogId','0') or 0)
    def exception_list(self):
        rows=[Input(key='editDialogId',text='ID чата',default='0',subtext='ID пользователя положительный, ID группы или канала отрицательный.'),
              Text(text='Настроить выбранный ID',subtext='Для чата из поля выше.',create_sub_fragment=lambda:self.exception_settings(int(self.get_setting('editDialogId','0') or 0)))]
        if self.archive:
            for did in sorted(self.archive.exceptions):rows.append(Text(text=str(did),create_sub_fragment=lambda did=did:self.exception_settings(did)))
        return rows
    def exception_settings(self,did):
        if not did:return [Divider(text='Сначала укажи ненулевой ID чата.')]
        return [Header(text='Чат '+str(did)),Selector(key=f'exception:0:{did}',text='Прочтение',default=0,items=['Общие настройки','Всегда отправлять','Не отправлять']),
                Divider(text='Исключение действует для этого чата независимо от общего переключателя.'),
                Selector(key=f'exception:1:{did}',text='Набор текста',default=0,items=['Общие настройки','Всегда отправлять','Не отправлять'])]
    def hidden_settings(self):
        rows=[Input(key='hiddenUserId',text='ID пользователя',default='0',subtext='Положительный числовой Telegram ID.'),
              Text(text='Скрыть пользователя',subtext='Скрывает диалог и его сообщения в группах локально.',on_click=lambda view:self.hide_user())]
        if self.archive:
            for uid,flags in sorted(self.archive.hidden.items()):
                rows.append(Text(text=str(uid),subtext='Нажми, чтобы вернуть отображение.',on_click=lambda view,uid=uid:self.unhide_user(uid)))
        return rows
    def notice(self,title,message):
        f=get_last_fragment()
        if f is None:return
        b=AlertDialogBuilder(f.getParentActivity());b.set_title(title);b.set_message(str(message));b.set_positive_button('Понятно',lambda d,w:d.dismiss());b.show()
    def open_settings(self,fragment=None):
        f=fragment or get_last_fragment()
        if f is None:return
        try:
            controller=jclass('com.exteragram.messenger.plugins.PluginsController').getInstance()
            plugin=controller.plugins.get(__id__)
            if plugin is None:raise RuntimeError('Plugin not registered: '+__id__)
            page=jclass('com.exteragram.messenger.plugins.ui.PluginSettingsActivity')(plugin)
            f.presentFragment(page)
        except Exception as e:
            self.log_error('open settings',e)
            self.notice('AyuGhost','Не удалось открыть настройки: '+str(e))
    def open_support(self):
        f=get_last_fragment()
        if f is None:return
        try:
            controller=jclass('org.telegram.messenger.MessagesController').getInstance(self.archive_account())
            controller.openByUserName('internetmodel',f,1)
        except Exception:
            try:jclass('org.telegram.messenger.browser.Browser').openUrl(f.getParentActivity(),'https://t.me/internetmodel')
            except Exception as e:self.log_error('support',e);self.notice('Поддержка','Напиши @internetmodel в Telegram.')
    def edit_deleted_mark(self):
        try:self._edit_deleted_mark()
        except Exception as e:
            self.log_error('marker editor',e)
            self.notice('Ошибка редактора',str(e))
    def _edit_deleted_mark(self):
        f=get_last_fragment()
        if f is None:return
        context=f.getParentActivity()
        edit=jclass('org.telegram.ui.Components.EditTextBoldCursor')(context)
        edit.setSingleLine(True);edit.setHint('Метка удаления')
        Theme=jclass('org.telegram.ui.ActionBar.Theme')
        try:provider=f.getResourceProvider()
        except Exception:provider=None
        # getColor(key, None) is ambiguous: ResourcesProvider or boolean[].
        def color(key):return Theme.getColor(key) if provider is None else Theme.getColor(key,provider)
        edit.setTextColor(color(Theme.key_dialogTextBlack))
        edit.setHintTextColor(color(Theme.key_dialogTextHint))
        edit.setCursorColor(color(Theme.key_dialogTextBlack))
        edit.setTextSize(16)
        edit.setText(str(self.option('deletedMark') or ''))
        b=AlertDialogBuilder(context);b.set_title('Метка удаления');b.set_view(edit)
        def save(d,w):
            value=' '.join(str(edit.getText()).split())[:32]
            self.set_setting('deletedMark',value,reload_settings=True);d.dismiss()
        b.set_positive_button('Сохранить',save)
        b.set_negative_button('Отмена',lambda d,w:d.dismiss());b.show()
    def archive_account(self):
        f=get_last_fragment()
        try:return int(f.getCurrentAccount())
        except Exception:return account()
    def archive_read(self,read,deliver):
        archive=self.archive
        if archive is None:return
        def ready(result,error):
            def display():
                if self.archive is not archive:return
                if error:self.notice('Ошибка архива',str(error))
                else:deliver(result)
            jclass('org.telegram.messenger.AndroidUtilities').runOnUIThread(Task(display))
        archive.read_async(read,ready)
    def show_deleted(self,did=None):
        archive=self.archive
        if archive is None:return
        a=self.archive_account()
        def deliver(rows):
            text='\n\n'.join(f'Чат {d}, сообщение {m}\n{body or "[медиа без подписи]"}' for d,m,date,body in rows)
            self.notice('Архив AyuGhost',text or 'Архив пуст. Включи сохранение удалённых. Старые сохранённые сообщения добавляются при открытии чата.')
        self.archive_read(lambda:archive.list_deleted(a,did),deliver)
    def show_history(self,ctx):
        obj=ctx.get('message');archive=self.archive
        if obj is None or archive is None:return
        a=int(ctx.get('account',account()));did=dialog(obj);mid=message_id(obj)
        def read():
            rows=archive.history(a,did,mid)
            texts=[f'{time.strftime("%d.%m %H:%M",time.localtime(date))}\n{text or "[медиа]"}' for date,text,data in rows]
            if not texts:
                for date,data in archive.legacy_history(did,mid):
                    try:texts.append(str(field(deserialize(data),'message','[медиа]')))
                    except Exception as e:self.log_error('legacy history',e)
            return texts
        self.archive_read(read,lambda texts:self.notice('История правок','\n\n'.join(texts) or 'Сохранённых правок пока нет.'))
    def show_diagnostics(self):
        if self.native is None:self.notice('AyuGhost','Перехваты выключены.');return
        entry=self.settings_entry
        menu_status='не установлено' if entry is None else (entry.last_error or ('строка добавлена' if entry.inserted else 'SettingsActivity: ожидает открытия'))
        self.notice('Диагностика',BUILD+'\nМеню настроек: '+menu_status+f'\nУстановлено перехватов: {len(self.native.handles)}\n\n'+('\n'.join(self.native.failures) or 'Ошибок регистрации нет. Проверка на устройстве всё равно необходима.'))
    def confirm_clear(self):
        f=get_last_fragment()
        if f is None:return
        b=AlertDialogBuilder(f.getParentActivity());b.set_title('Очистить локальный архив?');b.set_message('Сохранённые сообщения и история правок AyuGhost будут удалены. Настройки сохранятся.')
        def clear(d,w):self.archive.clear_archive();d.dismiss()
        b.set_positive_button('Очистить',clear);b.set_negative_button('Отмена',lambda d,w:d.dismiss());b.show()
    def stop_hooks(self):
        if self.native:self.native.stop()
        self.notice('AyuGhost','Перехваты остановлены. Для запуска выключи и включи плагин.')
    def toggle_ghost(self,ctx):
        self.set_setting('ghostEnabled',not bool(self.option('ghostEnabled')),reload_settings=True)
        self.notice('AyuGhost','Призрак включён' if self.option('ghostEnabled') else 'Призрак выключен')
    def hide_user(self,ctx=None):
        uid=int(self.get_setting('hiddenUserId','0') or 0)
        if ctx:
            user=ctx.get('user');uid=int(field(user,'id',ctx.get('userId',0)))
        if uid<=0:self.notice('AyuGhost','Укажи положительный ID пользователя.');return
        self.archive.set_hidden(uid);self.reconfigure_hooks();self.native.refresh(int((ctx or {}).get('account',account())))
        self.notice('AyuGhost','Пользователь скрыт локально.')
    def unhide_user(self,uid):
        self.archive.remove_hidden(uid);self.reconfigure_hooks();self.native.refresh(account());self.notice('AyuGhost','Пользователь снова виден.')
    def read_message(self,ctx):
        obj=ctx.get('message')
        if obj is not None:self.native.mark_read(int(ctx.get('account',account())),dialog(obj),message_id(obj))
    def add_menus(self):
        specs=[(MenuItemType.MESSAGE_CONTEXT_MENU,'История правок',self.show_history,'msg_edit'),
               (MenuItemType.MESSAGE_CONTEXT_MENU,'Отметить прочитанным',self.read_message,'msg_checks'),
               (MenuItemType.PROFILE_ACTION_MENU,'Скрыть локально',self.hide_user,'msg_block')]
        if self.option('ghostMenuButton'):
            specs.extend([(MenuItemType.MAIN_MENU,'AyuGhost',lambda ctx:self.open_settings((ctx or {}).get('fragment')),'msg_settings'),(MenuItemType.DRAWER_MENU,'AyuGhost',lambda ctx:self.open_settings((ctx or {}).get('fragment')),'msg_settings')])
        for kind,title,callback,icon in specs:
            self.menu_ids.append(self.add_menu_item(MenuItemData(menu_type=kind,text=title,on_click=callback,icon=icon)))
