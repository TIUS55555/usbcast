#!/system/bin/sh
# phone-mode.sh: back to a normal phone (MTP + adb). The USB identity below is a Samsung phone's.
G=/sys/devices/virtual/android_usb/android0
echo 0 > $G/enable
echo > $G/f_mass_storage/lun/file
echo 04e8 > $G/idVendor
echo 6860 > $G/idProduct
echo SAMSUNG > $G/iManufacturer
echo SAMSUNG_Android > $G/iProduct
getprop ro.serialno > $G/iSerial
setprop sys.usb.config none
sleep 1
setprop sys.usb.config mtp,adb
