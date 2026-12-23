"""Your voice, live: cleaned up, evened out and kept in time, in small pieces."""
import numpy as np

TALK_RATE = 16000       # from the page: 16 kHz, 16-bit mono
CUSHION_S = 0.15        # runs this far behind you (smooths out Wi-Fi)
PRESENCE = 0.6          # lift 1.8-3.6 kHz, where words are understood (0.6 = about +4 dB)
COMPRESSION = 3.0       # compressor ratio
LEVEL_DB = -7.0         # loudness it aims for, before the page's Transmit level


def to_pcm16(x):
    return (np.clip(x, -1, 1) * 32767).astype("<i2").tobytes()


def from_pcm16(data):
    return np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0


def lowpass_kernel(cutoff_hz, rate, taps):
    """Windowed-sinc low-pass FIR (odd `taps`), gain 1 at DC."""
    n = np.arange(taps) - (taps - 1) / 2
    h = np.sinc(2 * cutoff_hz / rate * n) * np.hamming(taps)
    return (h / h.sum()).astype(np.float32)


class Fir:
    """An FIR filter that runs on audio in pieces (keeps the tail between calls)."""

    def __init__(self, kernel):
        self.h = kernel
        self.reset()

    def reset(self):
        self.tail = np.zeros(len(self.h) - 1, np.float32)

    def __call__(self, x):
        x = np.concatenate([self.tail, x.astype(np.float32)])
        self.tail = x[len(x) - (len(self.h) - 1):]
        return np.convolve(x, self.h, mode="valid").astype(np.float32)


class Decimator:
    """src_rate -> dst_rate (a whole multiple) in pieces, with a proper low-pass first."""

    def __init__(self, src_rate, dst_rate):
        self.k = src_rate // dst_rate
        self.fir = Fir(lowpass_kernel(0.43 * dst_rate, src_rate, 255))
        self.phase = 0

    def reset(self):
        self.fir.reset()
        self.phase = 0

    def __call__(self, x):
        y = self.fir(x)
        out = y[self.phase::self.k]
        self.phase = (self.phase - len(y)) % self.k
        return out


def voice_shaper(rate=16000):
    """Cut the boom below ~250 Hz and lift 1.8-3.6 kHz a little: clearer, less stuffy."""
    taps = 257
    delta = np.zeros(taps, np.float32)
    delta[taps // 2] = 1
    high_pass = delta - lowpass_kernel(250, rate, taps)
    presence = lowpass_kernel(3600, rate, taps) - lowpass_kernel(1800, rate, taps)
    return Fir(high_pass + PRESENCE * presence)


class CatchUp:
    """Talk audio waiting to go out. What you say while the node keys up goes out late, and
    without this everything after it stays that late. So while more than CUSHION_S is
    waiting, the middle of each quiet gap is left out until it's live again. Words are never
    touched: 60 ms of quiet stays on both sides of them."""
    N = TALK_RATE // 50         # 20 ms blocks
    KEEP = 3                    # quiet blocks kept on each side of speech

    def __init__(self):
        self.rest = np.zeros(0, np.float32)
        self.blocks = []        # (audio, level)
        self.peak = 0.0         # recent loudest level: halves in about 3 s
        self.quiet_run = self.KEEP
        self.cut = None         # first block left out: blended into the next one (no click)
        self.dropped = 0

    def add(self, x):
        x = np.concatenate([self.rest, x])
        n = len(x) // self.N * self.N
        self.rest = x[n:]
        for b in x[:n].reshape(-1, self.N):
            level = float(np.sqrt(np.mean(b ** 2)))
            self.peak = max(self.peak * 0.995, level)
            self.blocks.append((b, level))

    def quiet(self, level):
        return level < max(0.004, 0.12 * self.peak)

    def next(self, waiting_s=0.0):
        """The next block to play (None = nothing waiting). waiting_s: already in the sound card."""
        while (len(self.blocks) > self.KEEP and self.quiet_run >= self.KEEP
               and len(self.blocks) * self.N / TALK_RATE + waiting_s > CUSHION_S
               and all(self.quiet(lv) for _, lv in self.blocks[:self.KEEP + 1])):
            b = self.blocks.pop(0)[0]
            self.cut = b if self.cut is None else self.cut
            self.dropped += 1
        if not self.blocks:
            return None
        b, level = self.blocks.pop(0)
        self.quiet_run = self.quiet_run + 1 if self.quiet(level) else 0
        if self.cut is not None:
            fade = np.linspace(0, 1, self.N // 2, dtype=np.float32)
            b = b.copy()
            b[:len(fade)] = b[:len(fade)] * fade + self.cut[:len(fade)] * (1 - fade)
            self.cut = None
        return b


class TalkProcessor:
    """Finds how loud you are, brings that up (or down) to the same level for every microphone,
    compresses, and rounds off the peaks (never over 0.95). Background noise in the gaps isn't
    brought up with the quiet syllables."""
    N = TALK_RATE // 200        # 5 ms
    GAP = 20.0                  # dB under your voice that counts as background, not speech

    def __init__(self, loud=-26.0):
        self.loud = loud        # your loud syllables, dBFS; kept from one Talk to the next
        self.env, self.gain = -90.0, 1.0

    def __call__(self, x):
        out = np.empty(len(x), np.float32)
        for i in range(0, len(x), self.N):
            b = x[i:i + self.N]
            level = 10 * np.log10(float(np.mean(b ** 2)) + 1e-12)
            self.env += (level - self.env) * (0.6 if level > self.env else 0.05)
            if self.env > self.loud:
                self.loud += (self.env - self.loud) * 0.1            # up in ~50 ms
            elif self.env > self.loud - 20:
                self.loud = max(-50.0, self.loud - 0.01)             # down 2 dB per second of speech
            under = max(0.0, self.loud - self.env)
            lift = min(under, self.GAP) * (1 - 1 / COMPRESSION)
            lift = max(0.0, lift - max(0.0, under - self.GAP))           # gaps: let go again
            goal = 10 ** ((LEVEL_DB - self.loud + lift) / 20)
            out[i:i + len(b)] = b * np.linspace(self.gain, goal, len(b), dtype=np.float32)
            self.gain = goal
        a = np.abs(out)
        over = a > 0.6
        out[over] = np.sign(out[over]) * (0.6 + 0.35 * np.tanh((a[over] - 0.6) / 0.35))
        return out
