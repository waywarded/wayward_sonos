import logging
import threading
import time
from enum import Enum
from wp_app_state import WpAppState
from wp_fav_art import WPFavArtCache


class WPAppStatus:

    def __init__(self):
        self.status = "Uninitialized"
        self.appState = WpAppState.UNINITIALIZED
        self.lastLogMessage = ""
        self.latestTrackInfo = None
        self.buttonEventListeners : dict = {}
        self.sonosFavs = {}
        self.favsRefreshRequested = False
        self.favsFetching = False
        self.favArt = WPFavArtCache()
        self.serviceNames = {}          # {service id: name}, from the speakers; fetched once with the favorites
        self.favTiles = []              # [(title, fav, PIL image or None)] as the favorites screen orders them, for the
                                        # Stream Deck; swapped whole
        self.artistArtUris = {}         # {shuffle artist: album_art_uri} for favArt, from the Sonos thread; swapped whole
        self.shuffle = None             # main group's shuffle, from the speaker's events; None until one arrives
        self.rooms = []                 # [(name, in the main room's group)] by name, for the rooms screen; swapped whole
        self.mainRoom = None
        self.roomsRefreshRequested = False
        self.resyncRequested = False
        self.noNetwork = False      # set by the Sonos thread when this machine has no network at all
        self.roomPending = None         # the room being added or removed, while the command is queued or running
        self.roomFailure = None         # (message, time.monotonic()) of the last failed add or remove
        self.mainRoomRequested = None   # a room picked as the new main room, for the Sonos thread

        # group volume of the main device; the volume dial asks, the Sonos volume worker does the network calls
        self.groupVolume = None
        self.volumeReadRequested = False
        self._volumeTarget = None
        self._volumeLock = threading.Lock()
        # each room's own volume, for the rooms screen's sliders; same worker, latest request per room wins
        self.roomVolumes = {}           # {room: volume}; swapped whole
        self._roomVolumeTargets = {}
        self._roomVolumeReads = set()

        # Sonos commands run on their own thread; the display reads these to show the tap was seen
        self.commandsPending = 0      # queued or running
        self.startingFav = None       # (title, fav) while a favorite is being started
        self.commandFailure = None    # (message, time.monotonic()) of the last failed command
        self.cancelRequested = threading.Event()    # set by the Cancel button; the running favorite stops waiting
        self._commandLock = threading.Lock()

    # also the step shown on the connecting screen
    def updateStatus(self, newStatus, log=True):
        self.status = newStatus
        if log:
            logging.info(f'-------App status: {self.status}-------')

    def updateAppState(self, newState: WpAppState):
        self.appState = newState
        logging.info(f'---------APP STATE: {str(self.appState)}--------')

    def setTrackInfo(self, trackInfo):
        self.latestTrackInfo = trackInfo
        logging.info(f'Updated track info: {trackInfo}')

    def log(self, message, logLevel=logging.INFO, display=True):
        self.lastLogMessage = message
        logging.log(logLevel, message)
        # TODO: display log message in UI if display == True

    def logSilent(self, message, logLevel=logging.INFO):
        self.lastLogMessage = message
        logging.log(logLevel, message)

    def subscribeToButtonEvent(self, eventName, handler):
        if not eventName in self.buttonEventListeners:
            self.buttonEventListeners[eventName] = []
        self.buttonEventListeners[eventName].append(handler)

    def clearButtonEventSubs(self):
        self.buttonEventListeners.clear()
        
    def dispatchEvent(self, eventName, **kwargs):
        if eventName in self.buttonEventListeners:
            for listener in self.buttonEventListeners[eventName]:
                listener(**kwargs)

    # swap in a whole new dict: other threads iterate sonosFavs, so never mutate it in place
    def setFavs(self, newFavs : dict):
        self.sonosFavs = newFavs

    # the display can't wait on the network, so it asks and the Sonos thread does the fetch
    def requestFavsRefresh(self):
        self.favsRefreshRequested = True

    # set together, the main room first, so the rooms screen never pairs a new list with an old main room
    def setRooms(self, mainRoom, rooms):
        self.mainRoom = mainRoom
        self.rooms = rooms

    # the rooms screen asks when it opens, since grouping done in the Sonos app doesn't reach us as an event
    def requestRoomsRefresh(self):
        self.roomsRefreshRequested = True

    # the rooms screen's refresh: a fresh event subscription and state as well as the room list
    def requestResync(self):
        self.resyncRequested = True
        self.roomsRefreshRequested = True

    def requestMainRoom(self, room):
        self.roomPending = room
        self.mainRoomRequested = room

    def roomFailed(self, message):
        self.roomFailure = (message, time.monotonic())

    def requestVolume(self, volume):
        with self._volumeLock:
            self._volumeTarget = volume

    # hands the latest requested volume to the worker exactly once; anything requested before it is superseded
    def takeVolumeTarget(self):
        with self._volumeLock:
            volume = self._volumeTarget
            self._volumeTarget = None
            return volume

    def requestVolumeRead(self):
        self.volumeReadRequested = True

    def requestRoomVolume(self, room, volume):
        with self._volumeLock:
            self._roomVolumeTargets[room] = volume

    def requestRoomVolumeRead(self, room):
        with self._volumeLock:
            self._roomVolumeReads.add(room)

    # ({room: volume} to set, {rooms} to read), each handed to the worker once
    def takeRoomVolumeWork(self):
        with self._volumeLock:
            targets, reads = self._roomVolumeTargets, self._roomVolumeReads
            self._roomVolumeTargets, self._roomVolumeReads = {}, set()
            return targets, reads

    def favsRefreshPending(self):
        return self.favsRefreshRequested or self.favsFetching

    def commandQueued(self, startingFav=None):
        with self._commandLock:
            self.commandsPending += 1
            if startingFav is not None:
                self.startingFav = startingFav
                self.commandFailure = None

    def commandFinished(self):
        with self._commandLock:
            self.commandsPending -= 1
            if self.commandsPending == 0:
                self.startingFav = None

    # the speaker carries on with whatever it was asked; the app just stops waiting and won't press play
    def requestCancel(self):
        self.cancelRequested.set()
        self.startingFav = None

    def commandFailed(self, message):
        self.commandFailure = (message, time.monotonic())

    def commandsBusy(self):
        return self.commandsPending > 0
