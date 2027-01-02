#!/bin/sh
# Create the topics, or bring their settings back to what is written here. Safe to re-run.
# The broker doesn't create topics by itself (auto.create.topics.enable=false), so a typo in a
# topic name is an error and not a new, empty topic.
set -eu

BROKER="${KAFKA_BOOTSTRAP_SERVERS:-kafka:19092}"
BIN=/opt/kafka/bin

create_topic() {
  name=$1 partitions=$2
  shift 2
  "$BIN/kafka-topics.sh" --bootstrap-server "$BROKER" --create --if-not-exists \
    --topic "$name" --partitions "$partitions" --replication-factor 1
  for setting in "$@"; do
    "$BIN/kafka-configs.sh" --bootstrap-server "$BROKER" --alter \
      --entity-type topics --entity-name "$name" --add-config "$setting"
  done
}

# Everything that happens in the store, keyed by a hash of the user ID (STOREFRONT.md section 9).
# Kafka keeps order within a partition, and one key always goes to one partition: a user's events
# stay in order, while three consumers can share the work.
#
# LogAppendTime: Kafka stamps messages with when they arrived. Retention goes by that stamp, and
# the simulator's events are dated months back: with the producer's time (the default), Kafka
# deletes them within minutes (tried it, see the drill log). The time that means something is `event_time`, inside the event.
create_topic store.events 3 message.timestamp.type=LogAppendTime retention.ms=604800000 # 7 days

# What PayGuard blocks, keyed by "kind:hash" (ADR-0031). Compacted, not deleted by age: Kafka
# keeps at least the latest message per key for good, so reading from the start gives the whole
# blocklist as it is now. One partition: it is small, and one partition keeps every key in order.
create_topic store.blocklist 1 cleanup.policy=compact message.timestamp.type=LogAppendTime
# What payguard-blocklist-sync couldn't read (broke the contract), kept for a person to look at.
create_topic store.blocklist.dlq 1 message.timestamp.type=LogAppendTime retention.ms=2592000000 # 30 days

"$BIN/kafka-topics.sh" --bootstrap-server "$BROKER" --describe --topic store.events
"$BIN/kafka-topics.sh" --bootstrap-server "$BROKER" --describe --topic store.blocklist
