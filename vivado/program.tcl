set root [file normalize [file join [file dirname [info script]] ..]]
set bit [file join $root build bit kaem.bit]
if {![file isfile $bit]} {
    error "Missing $bit — run vivado/build_bit.tcl first"
}

open_hw_manager
connect_hw_server
open_hw_target
set dev [lindex [get_hw_devices] 0]
current_hw_device $dev
set_property PROGRAM.FILE $bit $dev
program_hw_devices $dev
puts "Programmed $bit -> $dev"
close_hw_manager
