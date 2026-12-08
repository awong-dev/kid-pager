# Low-powered Kid Pager

<p align="center">
<img src="images/kid_pager_altoids.jpg" alt="Altoid tin kid pager exterior" height="230">
<img src="images/kid_pager_altoids_prototypes_inside.jpg" alt="Altoid tin kid pager prototype interiors" height="230">
</p>

## What is this?
This project builds a simple, customizable, location enabled, pager-style
device with an accompanying Relay Server that enables basic chat and location
services so that parents can talk to their kids without dealing with the
headache of smart watches.

The internals are based off the "Walter" making it a real, internationally certified,
cellphone.

Being a text-based system, it can be filled with an ultra-cheapo data-only
SIM card meant for IoT devices (eg. ~$2/month Soracom Global Roaming card).

That can connect to a server side (the "Relay Server") that you run at
home (think Plex server) or on a free-tier cloud service.  You "install"
the Relay Server progressive webapp onto your phone so it can send
notifications and now you have a little self-contained messaging system.


## Why does this exist?
Cause using expensive smart watches with also expensive cellular plans just so kids
can message their parents is ridiculous.

I don't want to input things with touch or voice.
I don't want to charge it every night.
I don't want a scratchable screen on the outside.
I don't want $6.50/month minimum just so I can say "on my way".
I don't want to learn whatever parental control ecosystem is there.

I just want something that can allow communication in need. Location
is a bonus.


## Why didn't you just buy a flip phone?
Challenge? Also wanted to know if I could make it $2/month for younger
kids going out with a bicycle...and I wanted a way to hack in bridge
functionalities for SMS, Whatsapp, Google Chat, etc, for older kids.

Can't do that with a flip phone and minimalist phones are still too
powerful. A major feature of this thing is that the hardware is really
limited :)

## What are the basic features?

For the current Altoid Tin prototype it has:
   * $2-$3/month for a Soracom global coverage SIM that talks to a Relay Server that you run.
   * 2 week battery life
   * 2.9" e-ink screen. This means ZERO blue light
   * _sluggish_ UI response (think Kindle) to increase threshold for usage
   * GPS/GNSS and cell-tower location
   * full QWERTY keyboard
   * Temperature monitor cause everyone needs hourly charts of their kid's
     backpack temperature.

You can easily upgrade it to support SMS by putting in a texting capable
SIM card though it will cost more than the Soracom.

You can also extend functionality to provide controlled access to things like
WhatsApp or Google Chat using the hacky android bridge in this repository
so that the device can drive an old Android Phone that you leave sitting at
home on wifi.

Or maybe vibe code your own bridge into an AI agent that runs a headless
browser with your kid's credentials to chat. Sky's the limit here.

## Can I make one?

YES!  But...you'll need basic soldering skills and enough technical knowledge
to run an internet facing server.

### The software stack (aka the Relay Server)
You need 2 servers: an MQTT server that handles messages to and from the
device, and then a web server that is both the chat application as well
as the device administration service.

You can run these locally or on something like Google Firebase. The Home
Server is the easiest.

#### Home Server
This is similar complexity to setting up a Plex server.

You need
  1. A domain name that points to your home server.
  2. A machine to run the MQTT and Web servers on.
  3. Port forwarding from your router to the home server

The domain name is *required* as it https (encryption) to your server.
Luckily, it's easy and free to use something like [dynv6](https://dynv6.com/)
for Dynamic DNS.

Running the two servers can be accomplished using the docker compose
configurations in this repository.  It should essentially be 4 commands:

```bash
git clone https://github.com/awong-dev/kid-pager.git
cd kid-pager/home
./setup.sh
docker compose up -d
```

This will start up the MQTT Server, the Relay Server, and then front them
both with a Traefik reverse proxy that provides https termination
using LetsEncrypt.

If the machine already runs a reverse proxy of its own, `./setup.sh --own-proxy`
leaves Traefik out and prints what to add to yours instead: see
[home/README.md](home/README.md#behind-your-own-reverse-proxy).

For port forwarding, use the information printed out by `setup.sh` to
forward the two ports to your server on your internet router.


### The hardware build
The hardware design is open source and has been optimized for use with
JLCPCB.

The design is targeted at hobbyists who know basic soldering, are comfortable
ordering parts off Digikey ([part list here](hardware/PERIPHERALS-BOM.md)),
and are willing to learn how to submit an order to JLCPCB to fabricate a
PCB plus have their machinery solder all the components for you.

The JLCPCB order is mostly just clicking on a website, it's still a good
number of steps. Also, you must build a minimal of 2 boards in JLCPCB and
there's a minimal shipping fee so it's nice to pair up with a friend.

If you do all that you will eventually get a bunch of parts including
two PCBs sent to you from Hong Kong that look like:

<img src="images/v1_carrier_board_lego.jpg" alt="V1 Carrier Board + Panel board" height="300" />

The larger board (carrier) fits on top of the Walter Module. The smaller
board is an interface to an E-ink screen. Connecting it together, it looks
like

<img src="images/partially_assembled_carrier.jpg" alt="Partially assembled carrier board" width="50%" />

In terms of soldering, there are 2 required things:

  1. Solder all 28 pins of the Walter to the Carrier.
  2. Splice 6 wires to the JST-SH connectors for the battery and the keyboard

If you want to add a little piezo speaker or a haptic feedback coin, those require
2 more splices each.

Then it's just plugging things in and finding an enclosure you like. The
prototype uses an altoids tin, but frankly it's less than ideal because
the metal exterior requires a beefy and expensive external antenna. If
you had a plastic case, you could use the "flex antennas" instead. Then
it's just a matter of stuffing everything in and holding it in place with
tape or hot glue.

Note that the largest thing on the device is the QWERTY keyboard. It
would be an easy change to swap in a T9 system and a smaller screen which
would make the form factor closer to the old Nokia candybar phones.

Also note that it's not super cheap especially as shipping costs dominate
for small volumes.  Parts + Shipping + Tarrifs for just one is probably
around $150 to $250 depending on which variant of the hardware PCB + 
antennas you elect.  Of that you'll be spending upwards of $50 in
shipping and some ridiculous amount on tarrifs. Doing this in a batch
significantly amortizes the shipping costs (though not the tarrifs).

### Which Hardware files do I use?
There are 3 hardware releases currently. These are the 2 latest and
likely what folks want though I'm still waiting on shipment to do
final testing:

  1. [Carrier Minimal](https://github.com/awong-dev/kid-pager/releases/tag/hw-v1-minimal)
  2. [Carrier V2](https://github.com/awong-dev/kid-pager/releases#release-hw-v2)

Carrier Minimal is the cheapest and smallest. It's probably the right choice
for most folks.

Carrier V2 differents from the previous in that it adds a second USB-serial
interface (you DO NOT want to plug in both USB ports at the same time) in
a different orientation.  This was me just trying not to cut a second hole in
the altoids tin. It was not the best idea and is more expensive cause you
need more circuitry.

Lastly there is Carrier V1 which was my first attempt and has been fully built
plus tested.

  3. [Carrier V1](https://github.com/awong-dev/kid-pager/releases/tag/hw-v1)

My suggestion is to go with Carrier Minimal unless you have a big reason to
do otherwise.

## How long did it take to build this?
With heavy use of Claude Fable for firmware + web server, ~1 week from
idea to fragile tangle-o-wires prototype connecting off-shelf parts from
Digikey backed by a free-tier serverless cloud deployment.

Then about 2 more weeks to get it into an Altoid Tin that is held together
by ~50 small solder joints, E6000 and lots of electrical tape. (h/t to
[shiggy730](https://github.com/shiggy730) for pointing me at the
[Altoids Cyberdeck](https://hackaday.io/project/205598-altoids-tin-mini-cyberdeck)
and to my kid + the SPS Data Nerds for cheerleading that design direction).

Then about 3 more weeks to design and fab the first carrier PCB and ship
it here from Hong Kong. Claude was very useful in finding parts -- especially
ones with Chinese data sheets -- but the schematic and PCB layout were done
by hand cause...wow...AI is not ready to do that yet.

Then another couple of weeks tweaking the PCB designs (on revision #3
that is about 30% cheaper) and reviewing docs + critical code for release.

This is hacky vibe coded software with hobbyist-grade hardware.  But it's
also been working for months in a kid's backpack so it's "good enough."

What we have is something that can run for a few dollars a month, be
rugged in a backpack, and go about 2 weeks on a single charge (obviously
depends on what battery you pick).  Also, the server-side can run on
a Raspberry Pi or free-tier serverless cloud offerings.

## Privacy and Parental controls
The messaging security controls were modeled after a network firewall. Your
Relay Server configures, per contact, if

  1. A pager can send message to contact
  2. A pager can receive message from contact
  3. Contact may view or request location of a pager

For new and unknown contacts you can also set a policy to default allow or deny
any of the above.

For example, a sensible configuration might be:
  1. Allow all send/receive from contacts in the Address Book (which is parent controlled)
  2. Allow SMS to unknown contacts on SMS ONLY if initiated by the pager. For such contacts log and immediately notify the parent. This allows a kid to help a friend talk to the friend's parent.
  3. Disallow delivery of all inbound SMS from unknown contacts but log them and forward to the parent. Prevents spam and also some protection against cyberbullying/harassment.

The system can also be extended with filters.  You could imagine throwing in a
small LLM model with text analysis to check for cyberbullying.

## Design Details

### Kidpager Relay Server + Native Chat
The central system is called the Relay Server.

It is a web-technology server for handling multi-party chats, sending notifications,
holding location data, and providing basic device management (registering devices,
pushing firmware, etc).

The Relay Server is the central point of control with all messages passing
through it so a parent can allow/deny/audit communications as makes
sense for their family.

It exports a web interface that can be used for sending/receiving chats
as well as for device management. This means your child can log into the
webpage at the home computer if they want instead of using the device
hardware allowing for access to a full keyboard when at home.

For the parent, the webpage is a "Progressive WebApp" and can be "installed"
on to your phone so that you can receive push notifications for new messages
from the native chat system.  This is actually not required for usage if
SMS or bridges into other chat systems are used (see later sections).

The Relay Server is designed to run on the free tier of Google Firebase.
There is also a docker version so you can have complete control of the data.

### Talking to other families (Federation)

There is also federation support so that two families with different Relay
servers can register one-another to send messages back and forth.

It is also possible to host multiple families on one Relay Server. Which
one makes sense depends on data privacy considerations as to who may
access location + chat history for each family. In a multi-tenancy setup,
the admin has access to multiple families worth of data, but one admin
could host the setup for many people.

In a federated approach, only the authorized chat messages that cross the
boundaries are forwarded but each family would have to run their own server.

### Extension #1: SMS
As a child gains more independence, being able to send messages to
others with SMS allows them the independence to extend their messaging
network.

Also, in emergency situations, it is frustrating to have a cellular
device, but not be able to reach someone even if you have their phone number.

Enabling SMS can be done by replacing the data-only Soracom SIM with one
that supports SMS as well.

The SMS capable SIM can be used two ways:
  1. Installed directly on the device in place of the Soracom SIM.
  2. Installed in an android phone that you remote control (see Android Bridge section)

For (1), the SIM will also need a small data plan. For (2), it can be
an SMS only plan.

In either configuration, because it is a child device, all SMS
communication is controlled by the Relay Server. Even in configuration
#1, though the device technically receives the SMS directly, the firmware
actually just passes it back up to the Relay Server so policies can be
applied. Only if it is deemed okay is it passed back to the child. This way
no random SPAM SMS messages can come through and the Relay Server always
maintains control over what the device can do.

### Extension #2: Android Bridge for SMS/WhatsApp/Google Chat/etc
This is a total hack that will likely be flaky but has worked
pretty well so far.

For this, you:
  1. Get an old android phone and leave it permanently plugged in
  at home.
  2. Install a SMS-only SIM card into that phone. (Now you have
  two SIM cards -- the $2/month Soracom in the Kid Pager device and
  a cheapo $5/month SMS-only one in the Android)
  3. Connect the phone to your wifi network to remove the need for data.
  4. Install whatever chat-apps you want and log them in.
  5. Side-load the custom Android Bridge app here that allows the Chat
  Server to remote control the Android phone.

The Android Bridge app works effectively as a remote-control for
the phone. When the pager wants to do an SMS or talk to WhatsApp
or Google chat, it sends a message to the Relay Server which then
directs the phone to forward it onwards. Incoming messages follow
that path in reverse.

Adding a new app can be done by directing Claude to vibe code an
interface.

Note that the bridge does NOT give the pager device access to an entire
chat app (eg all WhatsApp contacts). Rather it subscribes to individual
conversations through the Relay Server. This is clunky but in a way better because
you have more fine grained control.

Why go through this complexity? Because ultimately, a custom closed
Relay Server, even with SMS, is too restrictive for the modern
communication environment.

However, any such bridge is fragile relying on hacks to watch
notifications, drive the UI via accessibility features, etc. It will likely
have bugs as time goes on.


## FAQ

### What happens with pictures and videos?

This thing is intentinoally text only. The chat server will send a note
that an [image] or [video] was sent but that's it.


### What about other languages?
The pager is built around unicode and is i18n ready! I even asked Claude to leave some hooks for an
IME (which could also be used for T-9 and predictive typing).  The problem with languages is fonts
and how much space to use in the font.  Currently, I have it doing a large chunk of Chinese and some
emojis. But you can swap that out.  The font is stored in a different partition from the code
and can be updated from the web.


### How do you update the firmware?
The Relay Server is able to push updates down for an Over The Air update (OTA) using the ESP32's OTA
infrastructure.  This allows pushing fonts also.  Firmware pushes use delta encoding making them
often around 50KB to 70KB in size which works perfectly fine in a 100MB/month data plan.


### How does the protocol work?

In a nutshell, a provisioned Pager device maintains a connection to an MQTT
broker which provides a bidirectional channel to and from the Relay Server's
REST APIs. Provisioning binds a pager to a broker and provides certs to
authenticate, sign, and/or encrypt messages as needed.

This channel is used to send chat messages, location, and status updates. Data
is encoded in a signed CBOR blob.

MQTT is used instead of a direct TCP connection because it allows the Pager modem
to make heavy use of eDRX power saving mode on LTE-M where it can sleep
while still staying on the network.

On a non-Soracom SIM, this connection is done with MQTTS using the provisioned
certs. This ensures an encrypted transmission across the open internet back to
the Relay Server, but incurs a fairly high TLS overhead for sending really short
messages.

With a Soracom SIM, Soracom Beam is used to avoid this. Instead of doing TLS
ourselves, plain MQTT is used to the Soracom Beam server. For this first hop,
we rely on the LTE layer to provide encryption which vastly reduces data usage
from the Pager on the cell plan. Soracom Beam's proxy then creates an MQTTS
connection to our broker for transiting the open internet. Soracom's security
model guarantees a secure network between the LTE termination and their
Beam endpoint so the threat model basically reduces to a nation state that has
broken into a telco system. That seems a good trade for saving
a lot of encryption handshake overhead (data usage + battery usage).

The Relay Server itself is just standard web techs (https, etc).


### How does location tracking work?

Location is derived from both cell-tower triangulation as well as taking an
optional GNSS (superset of GPS) "fix" on the current location and broadcast
to the server.  The frequency of updates depends on whether the device is
in motion.  The device has an accelerometer which, when activated, causes
a faster location send. Otherwise, if it's just sitting in a backpack
for an hour, energy isn't wasted on updating location.

By nature of being on a cellular network, there is always some location
data available for free just by nature of talking to a cellular antenna.
Within this part of Seattle, the precision is frequently only a bit
worse than GNSS while also working inside buildings (that have cell
signal). Powering on the GNSS antenna also takes a lot more power.

However, if one wants it, a GNSS antenna can be fitted on the device
so it can do a real GPS fix when there is line-of-sight to the sky.


### Can location be requested?

Yup. The Relay Server can send a signal down to tell the firmware that
location has been requested.


### Does the kid get to control or know if you've read location/messages?

Cuerrently no, but  this can be controlled in the server. The default in
an upcoming change will be to notify the child if the parent has viewed
or requested their location, or viewed a messages.  You could also
make it so the parent requests permission to view. All of this notification
is "honor system" by the system admin but it feels nice.


### Can I introduce filters on messages?

This thing is a fairly simple web app that was almost entirely built with Claude
so by default there's no such functionality.

But because it is so simple, if you wanted to modify it so that messages
pass through some filter to do something (eg, search for the word "applejack"
so that you can send an emergency broadcast to the City Spies), it'd be
very easy.

Or if you want to get super fancy, you could imagine sending everything into
an LLM that tries to do some sort of advanced cyberbullying detection...or
even process a code-switched multi-lingual chat to always provide some
sort of base translation.

You can pretty much do whatever you want.

But, personally, I think the expected use case is meant for "r u here yet?"
messages where the response is stuff like "almost. 5m."


### Repository layout

| Path | What it is |
|---|---|
| `docs/` | Design documents. Start at `docs/README.md`. `PROTOCOL.md` is the authoritative wire contract that code conforms to. |
| `firmware/` | ESP-IDF firmware for the Walter (ESP32-S3 + Sequans GM02SP) device. See `firmware/README.md` for build and bench steps. |
| `relay/` | FastAPI relay: webhook ingest, routing, delivery backends, admin and conversation APIs, device provisioning, authentication, retention. See `relay/README.md` to run it locally. |
| `web/` | Next.js + MUI web app on Firebase (Auth, Firestore listeners, FCM). See `web/README.md`. |
| `bridge-android/` | Android app that relays a member's SMS, voice and chat conversations to the relay (the bridge phone). |
| `home/` | Docker Compose stack for running the whole service on one machine you own. `setup.sh` writes its configuration. See `home/README.md`. |
| `hardware/` | Carrier board and enclosure design files. |
| `infra/` | Terraform for GCP (Cloud Run, Firestore, Firebase Hosting and Auth, Scheduler, Tasks, Secret Manager, Workload Identity Federation). See `infra/README.md`. |
| `tools/` | `pager_client.py` (simulated device and server driver), `e2e_v2.py` (end-to-end suite against the local stack), `send.py`, `provision.py`, `emqx_setup.py`. |
| `.github/workflows/` | `ci.yml` runs the relay unit tests and the end-to-end suite on push. `deploy.yml` builds the relay image and applies Terraform on a push to `main`. |

### Running a development stack replicating Firebase

This is for development of the cloud based system.  Unlike the homeserver
config, this runs EMQX and Firebase emulators and the test suite.

```bash
# Start the local stack (EMQX, Firebase emulators, relay)
cd relay
docker compose up -d --build
cd ..
python3 tools/emqx_setup.py
```

```bash
# [optional] Run all test scenarios, in text and CBOR wire encodings
relay/.venv/bin/python tools/e2e_v2.py
relay/.venv/bin/python tools/e2e_v2.py --wire cbor

# Or run individual scenarios
relay/.venv/bin/python tools/e2e_v2.py bootstrap setup_code address_book
```

Scenarios: `bootstrap`, `text_roundtrip`, `allowlist`, `republish`, `location_periodic`,
`location_on_demand`, `retention`, `bytes`, `address_book`, `setup_code`, `sms_log`, `bridge`,
`bridge_voice`, `bridge_whatsapp`, `receipts`, `bridge_health`. The implementation is in
`tools/e2e_v2.py`.

Unit tests and manual checklists are documented in `relay/README.md`, `web/README.md` and
`firmware/README.md`.

### Can I run this on the cloud w/o a home server?
Running on the Cloud can be done using the free tiers of EMQX as well
as Google Firebase.  This offloads all the security and availability
concerns to the cloud provider but has more complexity in setup because
the two servers have to be made aware of each other and given a shared
secret for security.

TODO: describe all the following steps
  1. Use infra/bootstrap with terraform to setup basic firebase project
  2. Spin up Relay server in terraform using infra/envs/prod. note down mqtt keys, etc.
  3. Create Free account in [EMQX](https://www.emqx.com/en)
  4. Create an EMQX broker deployment
  5. Add an EMQX Data integration "Data Forward - HTTP Server" connector and give it the correct URL + keys.
  6. Ensure relay has the right address of the EMQX server


### Why is unicode so complicated?

... this is an off topic question.  But the answer is: BECAUSE LANGUAGES ARE COMPLICATED.
