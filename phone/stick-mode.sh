#!/system/bin/sh
# stick-mode.sh [file]: the phone shows itself to the TV as a USB stick (identity of a SanDisk Cruzer
# Edge, one LUN). The LUN must be writable: read-only, some TVs say "no USB device connected".
# Running it again with the same file is a virtual unplug and replug. Back to a phone: phone-mode.sh.
# Uses the older android_usb sysfs gadget (Android 5 and similar); ConfigFS gadgets need other commands.
G=/sys/devices/virtual/android_usb/android0
echo 0 > $G/enable
echo > $G/f_mass_storage/lun/file
echo 0 > $G/f_mass_storage/lun/ro
echo ${1:-/data/local/tmp/mnt/disk.img} > $G/f_mass_storage/lun/file
echo mass_storage > $G/functions
echo 0781 > $G/idVendor
echo 556b > $G/idProduct
echo 0100 > $G/bcdDevice
echo SanDisk > $G/iManufacturer
echo "Cruzer Edge" > $G/iProduct
echo 4C531001601028109999 > $G/iSerial
for a in bDeviceClass bDeviceSubClass bDeviceProtocol; do echo 0 > $G/$a; done
echo 1 > $G/f_mass_storage/board_support_luns
echo 1 > $G/enable
