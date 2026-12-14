import threading
import time
import logging

import StreamDeck
from StreamDeck.DeviceManager import DeviceManager
from StreamDeck.ImageHelpers import PILHelper
from PIL import Image
from wp_app_status import WPAppStatus, WpAppState
from wp_button_label import renderButtonLabel

class WPStreamDeckUI:

    def __init__(self, config, appStatus):
        self.config = config
        self.status : WPAppStatus = appStatus
        self.running = False
        self.deckDevice: StreamDeck | None = None
        self.commandButtons = {}
        self.contentButtons = {}
        self.prevPlayAsset = ''
        self.page = 0
        self.shownFavs = None       # (favTiles list, page) the favorite keys were drawn for; redrawn only when it changes
        self.wake = threading.Event()   # a page key: redraw now rather than at the next tick

    def connectAndMonitor(self):
        while self.running:
            if self.deckDevice is None or not self.deckDevice.connected():
                self.deckDevice = None
                self._tryConnect()
                time.sleep(5)
            else:
                self._updateTransportButtons()
                self._updateFavButtons()
            self.wake.wait(1)
            self.wake.clear()

    def _tryConnect(self):
        if not (self.deckDevice is None) and self.deckDevice.connected():
            return

        try:
            allDecks = DeviceManager().enumerate()
            if not allDecks:
                print('no streamdeck devices found')
                return
            self.deckDevice = allDecks[0]
            self.deckDevice.open()
            self.deckDevice.set_brightness(80)
            self.deckDevice.set_key_callback(self.onKey)
        except Exception as e:
            self.deckDevice = None
            logging.warning(f"failed to connect to streamdeck device: {e}")
            return
        self._setupTransportButtons()
        self.shownFavs = None
        self._updateFavButtons()

    def _setupButton(self, buttonId, imagePath, command, params, isCommand = True):
        if self.deckDevice is None:
            return

        print(f'{imagePath}')
        img = Image.open(imagePath).convert('RGB')
        target_size = self.deckDevice.key_image_format()['size']
        logging.info(f'target_size: {target_size}')
        img = img.resize(target_size)

        # convert to deck format
        nativeImg = PILHelper.to_native_format(self.deckDevice, img)
        self.deckDevice.set_key_image(buttonId, nativeImg)

        if isCommand:
            self.commandButtons[buttonId] = {'command':command,'params':params}
        else:
            self.contentButtons[buttonId] = {'command':command,'params':params}


    def _setupButtonWithLabel(self, buttonId, image, label, command, params, isCommand):
        if self.deckDevice is None:
            return

        target_size = self.deckDevice.key_image_format()['size']

        img = renderButtonLabel(target_size, label, image)
        
        nativeImg = PILHelper.to_native_format(self.deckDevice, img)
        self.deckDevice.set_key_image(buttonId, nativeImg)

        if isCommand:
            self.commandButtons[buttonId] = {'command': command, 'params': params}
        else:
            self.contentButtons[buttonId] = {'command': command, 'params': params}


    def _setupTransportButtons(self):
        self.commandButtons.clear()

        asset = self.config.getSubkey('deck', 'vol_up_button_asset')
        self._setupButton(4, asset, 'vol_up', [])

        asset = self.config.getSubkey('deck', 'vol_down_button_asset')
        self._setupButton(0, asset, 'vol_down', [])

        asset = self.config.getSubkey('deck', 'play_button_asset')
        self._setupButton(2, asset, 'play', [])

        asset = self.config.getSubkey('deck', 'next_button_asset')
        self._setupButton(3, asset, 'next', [])

        asset = self.config.getSubkey('deck', 'prev_button_asset')
        self._setupButton(1, asset, 'prev', [])


    # the top row is transport; the rest is favorites, in the favorites screen's order and art, except the bottom
    # row's corners: previous and next page, blank when there's no page that way
    def favKeys(self):
        rows, cols = self.deckDevice.key_layout()
        last = (rows - 1) * cols
        return [key for key in range(cols, rows * cols) if key not in (last, rows * cols - 1)], last, rows * cols - 1

    def _updateFavButtons(self):
        if self.status is None:
            return
        tiles = self.status.favTiles    # snapshot: the display swaps in a new list
        keys, prevKey, nextKey = self.favKeys()
        pages = max(1, -(-len(tiles) // len(keys)))
        self.page = min(self.page, pages - 1)
        if self.shownFavs == (tiles, self.page):
            return
        self.shownFavs = (tiles, self.page)

        self.contentButtons.clear()
        first = self.page * len(keys)
        for i, key in enumerate(keys):
            if first + i < len(tiles):
                title, fav, img = tiles[first + i]
                self._setupButtonWithLabel(key, img, title, 'play_fav', {'fav': fav}, False)
            else:
                self.deckDevice.set_key_image(key, None)
        self._setupPageButton(prevKey, 'favs_prev_page_asset', 'assets/PagePrevBtn.png', -1, self.page > 0)
        self._setupPageButton(nextKey, 'favs_next_page_asset', 'assets/PageNextBtn.png', 1, self.page < pages - 1)

    # the favorites screen's chevrons, on black
    def _setupPageButton(self, key, assetKey, default, step, shown):
        self.contentButtons.pop(key, None)
        if not shown:
            self.deckDevice.set_key_image(key, None)
            return
        size = self.deckDevice.key_image_format()['size']
        chevron = Image.open(self.config.getSubkey('layout', assetKey, default)).convert('RGBA')
        chevron.thumbnail((size[0] // 2, size[1] // 2))
        img = Image.new('RGB', size, (0, 0, 0))
        img.paste(chevron, ((size[0] - chevron.width) // 2, (size[1] - chevron.height) // 2), chevron)
        self.deckDevice.set_key_image(key, PILHelper.to_native_format(self.deckDevice, img))
        self.contentButtons[key] = {'command': 'page', 'params': {'step': step}}

    def _updateTransportButtons(self):
        if self.deckDevice is None:
            return

        playAsset = self.config.getSubkey('deck', 'play_button_asset')
        pauseAsset = self.config.getSubkey('deck', 'pause_button_asset')

        if self.status is None or self.status.appState != WpAppState.CONNECTED or self.status.latestTrackInfo is None:
            # not connected
            self.deckDevice.set_brightness(40)
            self._setupButton(2, playAsset, 'play', [])
            return

        self.deckDevice.set_brightness(80)
        trackInfo = self.status.latestTrackInfo
        if trackInfo.isPlaying():
            if self.prevPlayAsset != pauseAsset:
                self._setupButton(2, pauseAsset, 'pause', [])
                self.prevPlayAsset = pauseAsset
        else:
            if self.prevPlayAsset != playAsset:
                self._setupButton(2, playAsset, 'play', [])
                self.prevPlayAsset = playAsset

    def onKey(self, deck, key, state):
        logging.info(f'streamdeck key: {key}, {state}')
        if key in self.commandButtons:
            print(f'command: {self.commandButtons[key]}')
            if state != 0 and not self.status is None:
                self.status.dispatchEvent('transport',control = self.commandButtons[key].get('command',''))
        elif key in self.contentButtons and self.contentButtons[key].get('command') == 'page':
            # paging stays on the deck; drawn by the loop, so only one thread writes to it
            if state != 0:
                self.page = max(0, self.page + self.contentButtons[key]['params']['step'])
                self.wake.set()
        elif key in self.contentButtons:
            print(f'content: {self.contentButtons[key]}')
            if state != 0 and not self.status is None:
                self.status.dispatchEvent('content',control = self.contentButtons[key].get('command',''), params = self.contentButtons[key].get('params',{}))


    def start(self):
        self.status.updateStatus("Starting Streamdeck thread...")
        self.running = True
        t = threading.Thread(target=self.connectAndMonitor, daemon=True)
        t.start()

