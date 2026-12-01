#include <CoreAudio/CoreAudio.h>
#include <stdio.h>
#include <unistd.h>

/* No microphone access: observe only the default output route and jack source. */
static UInt32 read_value(AudioObjectID object, AudioObjectPropertySelector selector,
                         AudioObjectPropertyScope scope) {
    AudioObjectPropertyAddress address = {selector, scope, kAudioObjectPropertyElementMain};
    UInt32 value = 0, size = sizeof(value);
    AudioObjectGetPropertyData(object, &address, 0, NULL, &size, &value);
    return value;
}

static OSStatus route_changed(AudioObjectID object, UInt32 count,
                              const AudioObjectPropertyAddress *addresses, void *context) {
    (void)object; (void)count; (void)addresses; (void)context;
    puts("changed");
    return noErr;
}

static void observe_device(AudioObjectID device, int add) {
    if (!device) return;
    AudioObjectPropertyAddress properties[] = {
        {kAudioDevicePropertyDataSource, kAudioDevicePropertyScopeOutput, kAudioObjectPropertyElementMain},
        {kAudioDevicePropertyJackIsConnected, kAudioDevicePropertyScopeOutput, kAudioObjectPropertyElementMain},
        {kAudioDevicePropertyDeviceIsAlive, kAudioObjectPropertyScopeGlobal, kAudioObjectPropertyElementMain},
    };
    for (int i=0;i<3;i++) {
        if (!AudioObjectHasProperty(device, &properties[i])) continue;
        if (add) AudioObjectAddPropertyListener(device, &properties[i], route_changed, NULL);
        else AudioObjectRemovePropertyListener(device, &properties[i], route_changed, NULL);
    }
}
int main(void) {
    setbuf(stdout, NULL);
    AudioObjectPropertyAddress output = {kAudioHardwarePropertyDefaultOutputDevice,
        kAudioObjectPropertyScopeGlobal, kAudioObjectPropertyElementMain};
    if (AudioObjectAddPropertyListener(kAudioObjectSystemObject, &output, route_changed, NULL) != noErr) {
        puts("unavailable"); return 1;
    }
    AudioObjectID previous = 0;
    UInt32 source = 0, jack = 0;
    int initialized = 0;
    while (getppid() != 1) {
        AudioObjectID device = read_value(kAudioObjectSystemObject,
            kAudioHardwarePropertyDefaultOutputDevice, kAudioObjectPropertyScopeGlobal);
        if (!device || !read_value(device, kAudioDevicePropertyDeviceIsAlive, kAudioObjectPropertyScopeGlobal)) {
            if (initialized != -1) puts("unavailable");
            initialized = -1; usleep(100000); continue;
        }
        if (device != previous) { observe_device(previous, 0); observe_device(device, 1); }
        UInt32 next_source = read_value(device, kAudioDevicePropertyDataSource, kAudioDevicePropertyScopeOutput);
        UInt32 next_jack = read_value(device, kAudioDevicePropertyJackIsConnected, kAudioDevicePropertyScopeOutput);
        if (initialized != 1) puts("ready");
        else if (device != previous || next_source != source || next_jack != jack) puts("changed");
        previous = device; source = next_source; jack = next_jack; initialized = 1;
        usleep(100000);
    }
    return 0;
}
