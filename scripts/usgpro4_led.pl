#!/usr/bin/perl
# USG-Pro-4 front panel LED under EdgeOS, through the kernel's GPIO device.
#
#   usgpro4-led <pattern> [tempo] [seconds]   show a pattern by hand
#   usgpro4-led daemon [test-root]            follow the system state (usgpro4-led.service)
#
# Patterns are those of the USG firmware's /proc/gpio/led_pattern: one digit per step,
# 0 off, 1 blue (Octeon GPIO 14), 2 white (GPIO 15), 3 both; tempo = steps per minute.
# Only those two output pins are touched. With a test-root the daemon reads its state files
# below that directory and prints patterns instead of driving the pins.
#
# State            Pattern  USG firmware equivalent
#   upgrading      12       upgrading
#   booting        20       booting
#   default config 2        ready, not adopted
#   configured     1        adopted and running
#   stopped        0        stopped
use strict;
use warnings;

my $UPGRADING = "/var/run/upgrading";                       # kept by ubnt-upgrade
my $LOADED    = "/run/usgpro4-config-loaded";               # made by post-config.e220
my $CONFIG    = "/config/config.boot";
my $DEFAULT   = "/opt/vyatta/etc/config.boot.default";

my ($arg, @rest) = @ARGV;
my $usage = "usage: $0 <pattern of 0-3> [tempo] [seconds] | daemon [test-root]\n";
die $usage unless defined $arg;
my $root = $arg eq "daemon" && @rest ? $rest[0] : "";
my $handle;

sub levels { my $d = shift; return ($d & 1, $d >> 1) }

# struct gpiohandle_request / gpiohandle_data, big-endian; MIPS ioctl numbers.
sub open_lines {
    my $first = shift;
    return if $root ne "";
    open(my $f, "<", "/dev/gpiochip0") or die "gpiochip0: $!\n";
    my $i = "\0" x 68;
    ioctl($f, 0x4044B401, $i) or die "chip info: $!\n";
    my (undef, $label, $lines) = unpack("Z32 Z32 N", $i);
    die "unexpected GPIO chip '$label'\n" unless $label eq "octeon-gpio" && $lines >= 16;
    my $q = pack("N64 N C64 a32 N N", 14, 15, (0) x 62, 2, levels($first), (0) x 62, "usgpro4-led", 2, 0);
    ioctl($f, 0xC16CB403, $q) or die "request lines: $!\n";
    open($handle, "<&=", unpack("N", substr($q, 360, 4))) or die "line handle: $!\n";
}

sub show {
    my $d = pack("C64", levels(shift), (0) x 62);
    return if $root ne "";
    ioctl($handle, 0xC040B409, $d) or die "set lines: $!\n";
}

sub pause { select(undef, undef, undef, shift) }

# Config text without its version comment, which the boot-time migration may rewrite.
my %seen;
sub config_text {
    my $path = shift;
    my @st = stat($path) or return undef;
    my $id = "$st[1] $st[7] $st[9]";
    if (!$seen{$path} || $seen{$path}[0] ne $id) {
        open(my $f, "<", $path) or return undef;
        my $t = join "", grep { !m{^\s*(/\*.*)?$} } <$f>;
        $seen{$path} = [$id, $t];
    }
    return $seen{$path}[1];
}

sub state_pattern {
    return "12" if -e "$root$UPGRADING";
    return "20" unless -e "$root$LOADED";
    my ($c, $d) = map { config_text("$root$_") } $CONFIG, $DEFAULT;
    return defined $c && defined $d && $c eq $d ? "2" : "1";
}

if ($arg eq "daemon") {
    my $stop = 0;
    $SIG{TERM} = $SIG{INT} = sub { $stop = 1 };
    $| = 1;
    my ($cur, $n) = ("", 0);
    open_lines(2);
    until ($stop) {
        my $p = state_pattern();
        if ($p ne $cur) {
            print "pattern $p\n";
            ($cur, $n) = ($p, 0);
        }
        show(substr($p, $n++ % length($p), 1)) if length($p) > 1 || $n == 0;
        pause(length($p) > 1 ? 0.5 : 2);
    }
    show(0);
    print "pattern 0\n";
    exit 0;
}

my ($tempo, $secs) = @rest;
$tempo //= 120;
die $usage unless $arg =~ /^[0-3]{1,127}$/ && $tempo =~ /^[1-9]\d{0,3}$/ && ($secs // 0) =~ /^\d+$/;
my @p = split //, $arg;
open_lines($p[0]);
exit 0 if @p == 1;
my $end = defined $secs ? time + $secs : undef;
for (my $n = 1; ; $n++) {
    pause(60 / $tempo);
    last if defined $end && time >= $end;
    show($p[$n % @p]);
}
