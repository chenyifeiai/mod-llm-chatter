/*
 * mod-llm-chatter - outbound message delivery ownership
 */

#include "LLMChatterConfig.h"
#include "LLMChatterScreenshot.h"
#include "Guild.h"
#include "LLMChatterBossDialogue.h"
#include "LLMChatterDelivery.h"
#include "LLMChatterBGDelivery.h"
#include "LLMChatterGroup.h"
#include "LLMChatterGroupAwareness.h"
#include "LLMChatterGroupGuard.h"
#include "LLMChatterGroupInternal.h"
#include "LLMChatterHeardAudience.h"
#include "LLMChatterGuild.h"
#include "LLMChatterGuildPvP.h"
#include "LLMChatterGuildWorld.h"
#include "LLMChatterProximity.h"
#include "LLMChatterProximityFight.h"
#include "LLMChatterReplyHold.h"
#include "LLMChatterShared.h"

#include "Channel.h"
#include "ChannelMgr.h"
#include "Chat.h"
#include "Creature.h"
#include "DatabaseEnv.h"
#include "DBCStores.h"
#include "Group.h"
#include "Map.h"
#include "ObjectAccessor.h"
#include "ObjectMgr.h"
#include "Opcodes.h"
#include "Player.h"
#include "Playerbots.h"
#include "QueryCallback.h"
#include "QuestDef.h"
#include "QuestPackets.h"
#include "Random.h"
#include "StringFormat.h"
#include "World.h"
#include "WorldSession.h"

#include <algorithm>
#include <cctype>
#include <ctime>
#include <limits>
#include <map>
#include <unordered_map>

namespace
{
using SceneFacingKey = std::pair<uint32, uint32>;
struct SceneFacingState
{
    float orientation;
    time_t updatedAt;
    uint32 playerGuid;
};
static std::map<SceneFacingKey, SceneFacingState>
    _sceneOriginalFacings;

class DelayedNPCFacingResetEvent : public BasicEvent
{
public:
    DelayedNPCFacingResetEvent(
        ObjectGuid playerGuid, uint32 spawnId,
        float orientation)
        : _playerGuid(playerGuid)
        , _spawnId(spawnId)
        , _orientation(orientation)
    {
    }

    bool Execute(uint64 /*time*/,
                 uint32 /*diff*/) override
    {
        Player* player =
            ObjectAccessor::FindConnectedPlayer(
                _playerGuid);
        if (!player || !player->IsInWorld())
            return true;

        Creature* creature = FindCreatureBySpawnId(
            player->GetMap(), _spawnId);
        if (!creature || !creature->IsAlive()
            || creature->IsInCombat()
            || !IsSafeForChatterFacing(creature))
            return true;

        creature->SetFacingTo(_orientation);
        return true;
    }

private:
    ObjectGuid _playerGuid;
    uint32 _spawnId;
    float _orientation;
};

/// Wrap a free-text action so the client renders the
/// speaker's name in front of it.
///
/// CHAT_MSG_MONSTER_EMOTE does not prepend the name the way
/// a player's /e does. The client substitutes the name into
/// a literal "%s" inside the text instead, which is why
/// nearly every creature_text emote row is written as
/// "%s throws a rotten apple at $n." Without the
/// placeholder the name is simply never drawn.
std::string BuildEmoteLine(std::string const& action)
{
    std::string text = action;

    // A "%s" written by the model would swallow the name
    // substitution, so drop any it produced.
    for (size_t at = text.find("%s");
         at != std::string::npos;
         at = text.find("%s", at))
    {
        text.erase(at, 2);
    }

    return "%s " + text;
}

void ScheduleSceneFacingResets(
    uint32 eventId, uint32 delaySeconds)
{
    if (!eventId)
        return;

    for (auto it = _sceneOriginalFacings.begin();
         it != _sceneOriginalFacings.end();)
    {
        if (it->first.first != eventId)
        {
            ++it;
            continue;
        }

        uint32 spawnId = it->first.second;
        SceneFacingState const state = it->second;
        ObjectGuid playerGuid =
            ObjectGuid::Create<HighGuid::Player>(
                state.playerGuid);
        Player* player =
            ObjectAccessor::FindConnectedPlayer(
                playerGuid);
        Creature* creature = player && player->IsInWorld()
            ? FindCreatureBySpawnId(
                player->GetMap(), spawnId)
            : nullptr;
        if (creature && creature->IsInWorld())
        {
            creature->m_Events.AddEvent(
                new DelayedNPCFacingResetEvent(
                    playerGuid, spawnId,
                    state.orientation),
                creature->m_Events.CalculateTime(
                    delaySeconds * IN_MILLISECONDS));
        }
        it = _sceneOriginalFacings.erase(it);
    }
}

uint32 ExtractJsonUInt(
    std::string const& json, char const* key)
{
    if (!key || !*key)
        return 0;

    std::string marker = std::string("\"")
        + key + "\":";
    size_t pos = json.find(marker);
    if (pos == std::string::npos)
        return 0;
    pos += marker.size();
    while (pos < json.size()
        && std::isspace(
            static_cast<unsigned char>(json[pos])))
    {
        ++pos;
    }

    uint64 value = 0;
    bool foundDigit = false;
    while (pos < json.size()
        && std::isdigit(
            static_cast<unsigned char>(json[pos])))
    {
        foundDigit = true;
        value = value * 10
            + static_cast<uint64>(json[pos] - '0');
        if (value > std::numeric_limits<uint32>::max())
            return 0;
        ++pos;
    }
    return foundDigit ? static_cast<uint32>(value) : 0;
}

bool HasNonEmptyJsonString(
    std::string const& json, char const* key)
{
    if (!key || !*key)
        return false;

    std::string marker = std::string("\"")
        + key + "\":";
    size_t pos = json.find(marker);
    if (pos == std::string::npos)
        return false;
    pos += marker.size();
    while (pos < json.size()
        && std::isspace(
            static_cast<unsigned char>(json[pos])))
    {
        ++pos;
    }
    if (pos >= json.size() || json[pos] != '"')
        return false;
    ++pos;
    return pos < json.size() && json[pos] != '"';
}

bool IsDirectedProximityEvent(
    std::string const& eventType)
{
    return eventType == "proximity_player_say"
        || eventType == "proximity_player_conversation"
        || eventType == "proximity_player_emote";
}

bool IsFactionBoundReplyEvent(
    std::string const& eventType)
{
    return eventType == "player_general_msg"
        || eventType == "bot_group_player_msg"
        || eventType == "guild_player_message"
        || eventType == "guild_login_greeting";
}

// Event extra_data key (+ sequence): 1 when that chain line was
// heard by the group, 0 when it was sent but not to all of it.
// Mirrored in tools/chatter_db.py (CHAIN_HEARD_KEY_PREFIX).
constexpr char const* LLM_CHATTER_CHAIN_HEARD_KEY_PREFIX =
    "party_chain_heard_";
// Event extra_data key (+ sequence) the bridge sets to 1 before it
// queues a held follow-up at that sequence (chatter_db.py
// CHAIN_HELD_KEY_PREFIX): only such rows are bound to the group.
constexpr char const* LLM_CHATTER_CHAIN_HELD_KEY_PREFIX =
    "party_chain_held_";

// Party exchanges whose later lines are inserted held (no
// deliver_at) behind the line they answer: a welcome behind a join
// greeting, each batch greeting behind the previous one, a second
// reply behind the first, a composition comment behind the last.
// A held line is released only once the line before it (same
// event, sequence - 1) was heard by the group, and is cancelled
// otherwise.
static bool IsPartyChainEvent(std::string const& eventType)
{
    return eventType == "bot_group_join"
        || eventType == "bot_group_join_batch"
        || eventType == "bot_group_player_msg";
}

static void CancelHeldPartyFollowUps(
    uint32 eventId, uint32 sequence, char const* reason)
{
    CharacterDatabase.Execute(
        "UPDATE llm_chatter_messages "
        "SET delivered = 1, delivered_at = NOW(), "
        "drop_reason = '{}' "
        "WHERE event_id = {} AND sequence > {} "
        "AND delivered = 0 AND deliver_at IS NULL "
        "AND channel IN ('party', 'raid', 'battleground')",
        reason, eventId, sequence);
}

// Called after a chain line was sent, before its row is finalized:
// the bridge reads this outcome when it inserts a held follow-up
// after the line already went out (chatter_db.settle_held_follow_up).
static void SettlePartyChainAfterSend(
    uint32 eventId, uint32 sequence, bool heard)
{
    CharacterDatabase.Execute(
        "UPDATE llm_chatter_events "
        "SET extra_data = JSON_SET(extra_data, '$.{}{}', {}) "
        "WHERE id = {} AND JSON_TYPE(extra_data) = 'OBJECT'",
        LLM_CHATTER_CHAIN_HEARD_KEY_PREFIX, sequence,
        heard ? 1 : 0, eventId);
}

static void ReleaseOrCancelPartyChain(
    uint32 eventId, uint32 sequence, bool heard)
{
    if (!heard)
    {
        CancelHeldPartyFollowUps(
            eventId, sequence, "antecedent_not_heard");
        return;
    }
    CharacterDatabase.Execute(
        "UPDATE llm_chatter_messages "
        "SET deliver_at = DATE_ADD(NOW(), INTERVAL {} SECOND) "
        "WHERE event_id = {} AND sequence = {} "
        "AND delivered = 0 AND deliver_at IS NULL "
        "AND channel IN ('party', 'raid', 'battleground')",
        urand(sLLMChatterConfig->_groupFollowUpDelayMin,
            sLLMChatterConfig->_groupFollowUpDelayMax),
        eventId, sequence + 1);
}

// Rows whose spoken text belongs in the party's shared history:
// group chatter, plus the BG arrival greeting, which goes out on the
// BG channel but belongs to the party it was written for.
static bool IsPartyHistoryRow(
    std::string const& channel, std::string const& ownerSubsystem,
    std::string const& eventType)
{
    if (channel != "party" && channel != "raid"
        && channel != "battleground")
        return false;
    return ownerSubsystem == "group"
        || (channel == "battleground"
            && eventType == "bot_group_join_batch");
}

// Whether a line this bot speaks on channel now reaches every
// in-world member of the group the row was written for (groupId):
// the bot's current group or, in a BG, its original party; party
// chat inside a raid reaches only the bot's subgroup.
static bool ReachesWholeRowGroup(
    Player* bot, uint32 groupId, std::string const& channel)
{
    if (!bot || !groupId)
        return false;
    Group* sendGroup = bot->GetGroup();
    Group* original = bot->GetOriginalGroup();
    Group* target = nullptr;
    switch (LLMChatterHeard::PickTarget(groupId,
        sendGroup ? sendGroup->GetGUID().GetCounter() : 0,
        original ? original->GetGUID().GetCounter() : 0))
    {
        case LLMChatterHeard::Target::Current:
            target = sendGroup;
            break;
        case LLMChatterHeard::Target::Original:
            target = original;
            break;
        case LLMChatterHeard::Target::None:
            break;
    }
    return target && IsGroupWideAudience(
        bot, target, sendGroup,
        channel == "party" && sendGroup && sendGroup->isRaidGroup());
}

static QueryCallbackProcessor _worldOutboxQueries;
static bool _worldOutboxQueryPending = false;
static time_t _lastOutboxExpireSweep = 0;
static std::unordered_map<uint32, time_t> _handledWorldOutboxIds;
static time_t _lastOutboxIdPrune = 0;

static QueryCallbackProcessor _chatterDeliveryQueries;
static bool _chatterDeliveryQueryPending = false;
static std::unordered_map<uint32, time_t> _claimedChatterMsgIds;
static std::unordered_map<uint32, time_t> _retryBlockedMsgIds;
static std::unordered_map<uint32, uint8> _retryCountByMsgId;
static time_t _lastChatterIdPrune = 0;

static QueryCallbackProcessor _expiredSweepQueries;
static bool _expiredSweepPending = false;
static time_t _lastExpiredDeliverySweep = 0;

static QueryCallbackProcessor _dropCleanupQueries;

static void PruneTimestampMap(
    std::unordered_map<uint32, time_t>& tbl,
    time_t now,
    time_t& lastPrune)
{
    if (tbl.empty() || (now - lastPrune < 60 && tbl.size() < 512))
        return;
    lastPrune = now;
    for (auto it = tbl.begin(); it != tbl.end();)
    {
        if (it->second <= now)
            it = tbl.erase(it);
        else
            ++it;
    }
}

void FinalizeDroppedMessage(
    uint32 messageId,
    uint32 eventId,
    uint32 sequence,
    std::string const& eventType,
    char const* reason)
{
    CharacterDatabase.Execute(
        "UPDATE llm_chatter_messages "
        "SET delivered = 1, delivered_at = NOW(), "
        "drop_reason = '{}' WHERE id = {}",
        EscapeString(reason ? reason : "delivery_failed"),
        messageId);

    // A line whose speaker's group changed is unheard: nothing
    // later in the same event may answer it, whatever the event.
    bool groupDrop = reason
        && (std::string(reason) == "speaker_group_changed"
            || std::string(reason) == "scene_closed"
            || std::string(reason) == "cancelled_after_group_drop");

    // A held follow-up never answers a line that was not spoken.
    // (Directed events and group drops cancel every later line of
    // the event below, held ones included.)
    if (eventId && IsPartyChainEvent(eventType)
        && !IsDirectedProximityEvent(eventType) && !groupDrop)
        CancelHeldPartyFollowUps(
            eventId, sequence, "antecedent_not_delivered");

    if (!eventId
        || (!IsDirectedProximityEvent(eventType) && !groupDrop))
        return;

    // Record the drop on the event row first: a row the bridge
    // commits after the cancel below (General follow-up, extended
    // turn, transport line) is then dropped at delivery
    // (RowFollowsGroupDrop). The lowest dropped sequence is kept.
    if (groupDrop)
        CharacterDatabase.Execute(
            "UPDATE llm_chatter_events "
            "SET extra_data = JSON_SET(extra_data, '$.{}', "
            "LEAST(COALESCE(CAST(JSON_UNQUOTE(JSON_EXTRACT("
            "extra_data, '$.{}')) AS UNSIGNED), {}), {})) "
            "WHERE id = {} AND JSON_TYPE(extra_data) = 'OBJECT'",
            LLMChatterGroupGuard::kGroupDropSeqKey,
            LLMChatterGroupGuard::kGroupDropSeqKey,
            sequence, sequence, eventId);

    LOG_INFO("module",
        "LLMChatter: {} {} message {} (event {}) dropped: {}",
        groupDrop ? "group-guarded" : "directed",
        eventType, messageId, eventId,
        reason ? reason : "delivery_failed");

    // Release reply holds and cancel remaining lines asynchronously so
    // dropped-scene cleanup never blocks the world main loop.
    std::string const cancelReason = groupDrop
        ? "cancelled_after_group_drop"
        : "cancelled_after_directed_drop";
    _dropCleanupQueries.AddCallback(
        CharacterDatabase.AsyncQuery(Acore::StringFormat(
            "SELECT m.bot_guid, e.extra_data "
            "FROM llm_chatter_messages m "
            "JOIN llm_chatter_events e ON e.id = m.event_id "
            "WHERE m.event_id = {} AND m.sequence > {} "
            "AND m.delivered = 0 AND m.bot_guid > 0",
            eventId, sequence))
        .WithCallback([eventId, sequence, cancelReason](QueryResult held)
        {
            if (sWorld->IsStopped())
                return;
            if (held)
            {
                do
                {
                    Field* row = held->Fetch();
                    ReleaseBotReplyHold(row[0].Get<uint32>(),
                        row[1].IsNull() ? 0 : ExtractJsonUInt(
                            row[1].Get<std::string>(),
                            LLM_CHATTER_REPLY_HOLD_KEY));
                } while (held->NextRow());
            }

            CharacterDatabase.Execute(
                "UPDATE llm_chatter_messages "
                "SET delivered = 1, delivered_at = NOW(), "
                "drop_reason = '{}' "
                "WHERE event_id = {} AND sequence > {} "
                "AND delivered = 0",
                cancelReason, eventId, sequence);
        }));

    ScheduleSceneFacingResets(
        eventId,
        sLLMChatterConfig
            ? sLLMChatterConfig
                  ->_proxChatterFacingResetDelay
            : 0);
}
} // namespace


namespace
{
static void RecordWorldActionResult(
    uint32 outboxId, uint32 botGuidLow, uint32 playerGuidLow,
    std::string const& actionType, char const* status, char const* reasonCode,
    std::string const& detailJson, std::string const& followupPolicy)
{
    if (!outboxId || actionType.empty() || !status || !reasonCode)
        return;
    std::string safeAction = actionType.substr(0, 32);
    CharacterDatabase.EscapeString(safeAction);
    std::string safeStatus = std::string(status).substr(0, 16);
    CharacterDatabase.EscapeString(safeStatus);
    std::string safeReason = std::string(reasonCode).substr(0, 48);
    CharacterDatabase.EscapeString(safeReason);
    std::string safeDetail = detailJson.empty() ? "{}" : detailJson.substr(0, 1024);
    CharacterDatabase.EscapeString(safeDetail);
    std::string safePolicy = followupPolicy.empty() ? "failure_or_major" : followupPolicy.substr(0, 24);
    CharacterDatabase.EscapeString(safePolicy);

    CharacterDatabase.Execute(
        "INSERT IGNORE INTO llm_world_action_results "
        "(outbox_id, bot_guid, player_guid, action_type, status, reason_code, detail_json, followup_policy) "
        "VALUES ({}, {}, {}, '{}', '{}', '{}', '{}', '{}')",
        outboxId, botGuidLow, playerGuidLow, safeAction, safeStatus, safeReason, safeDetail, safePolicy);
}

static bool IsSocialExecutorAction(std::string const& action)
{
    return action == "trade_gold" || action == "trade_item" || action == "cast_buff" || action == "heal" ||
           action == "resurrect" || action == "conjure_and_trade" || action == "open_portal" ||
           action == "summon_player" || action == "assist_combat" || action == "come_here" ||
           action == "follow" || action == "lead_to" || action == "duel_request" || action == "duel_respond" ||
           action == "stop" || action == "cancel_plan" || action == "gift_gold" || action == "social";
}

static void EmitAiSpeechAndEmote(
    Player* bot, Player* target, Language lang,
    std::string const& replyChannel, std::string const& speech, std::string const& emoteText)
{
    if (!bot || !bot->IsInWorld())
        return;
    if (!emoteText.empty())
        bot->Unit::TextEmote(BuildEmoteLine(emoteText));
    if (speech.empty() || replyChannel == "none")
        return;
    if (replyChannel == "say")
    {
        bot->Say(speech, lang);
        return;
    }
    if (target && target->IsInWorld() && target->GetTeamId() == bot->GetTeamId())
        bot->Whisper(speech, lang, target);
}

static void ProcessSoulcoreWorldOutboxRows(QueryResult rows)
{
    if (!rows || sWorld->IsStopped())
        return;

    time_t const now = time(nullptr);
    PruneTimestampMap(_handledWorldOutboxIds, now, _lastOutboxIdPrune);

    do
    {
        Field* f = rows->Fetch();
        uint32 id = f[0].Get<uint32>();
        if (auto it = _handledWorldOutboxIds.find(id);
            it != _handledWorldOutboxIds.end() && it->second > now)
        {
            continue;
        }
        _handledWorldOutboxIds[id] = now + 120;

        std::string action = f[1].Get<std::string>();
        std::string replyChannel = f[2].IsNull() ? "whisper" : f[2].Get<std::string>();
        uint32 botGuidLow = f[3].Get<uint32>();
        uint32 targetGuidLow = f[4].Get<uint32>();
        std::string msg = f[5].IsNull() ? "" : f[5].Get<std::string>();
        std::string emoteText = f[6].IsNull() ? "" : f[6].Get<std::string>();
        std::string actionArgs = f[7].IsNull() ? "{}" : f[7].Get<std::string>();
        std::string followupPolicy = f[8].IsNull() ? "failure_or_major" : f[8].Get<std::string>();

        Player* bot = ObjectAccessor::FindConnectedPlayer(
            ObjectGuid::Create<HighGuid::Player>(botGuidLow));
        if (!bot || !bot->IsInWorld() || !IsPlayerBot(bot))
        {
            if (IsSocialExecutorAction(action) || action == "group_invite" || action == "guild_invite"
                || action == "loot_roll_pass" || action == "share_quest" || action == "set_busy_lease")
                RecordWorldActionResult(id, botGuidLow, targetGuidLow, action, "failed", "bot_offline", "{}", followupPolicy);
            CharacterDatabase.Execute(
                "UPDATE llm_world_outbox SET status='skipped', processed_at=NOW() WHERE id={}", id);
            continue;
        }

        if (bot->isAFK())
            bot->ToggleAFK();

        Language lang = bot->GetTeamId() == TEAM_ALLIANCE ? LANG_COMMON : LANG_ORCISH;
        bool ok = false;

        if (action == "world_say")
        {
            if (ChannelMgr* cMgr = ChannelMgr::forTeam(bot->GetTeamId()))
            {
                if (Channel* ch = cMgr->GetJoinChannel("世界", 0))
                {
                    if (!IsPlayerInChannel(bot, ch))
                        ch->JoinChannel(bot, "");
                    ch->Say(bot->GetGUID(), msg.c_str(), LANG_UNIVERSAL);
                    ok = true;
                }
            }
        }
        else if (action == "general_say")
        {
            std::string exactName = GetGeneralChannelName(bot->GetZoneId());
            if (!exactName.empty())
            {
                if (ChannelMgr* cMgr = ChannelMgr::forTeam(bot->GetTeamId()))
                {
                    for (auto const& [k, ch] : cMgr->GetChannels())
                    {
                        if (!ch || ch->GetName() != exactName)
                            continue;
                        if (!IsPlayerInChannel(bot, ch))
                            ch->JoinChannel(bot, "");
                        ch->Say(bot->GetGUID(), msg.c_str(), LANG_UNIVERSAL);
                        ok = true;
                        break;
                    }
                }
            }
        }
        else if (action == "whisper" || action == "say" || action == "none")
        {
            Player* target = targetGuidLow ? ObjectAccessor::FindConnectedPlayer(
                ObjectGuid::Create<HighGuid::Player>(targetGuidLow)) : nullptr;
            std::string effectiveChannel = replyChannel;
            if (action == "say")
                effectiveChannel = "say";
            else if (action == "whisper" && effectiveChannel.empty())
                effectiveChannel = "whisper";
            if (!msg.empty() || !emoteText.empty())
            {
                EmitAiSpeechAndEmote(bot, target, lang, effectiveChannel, msg, emoteText);
                ok = true;
            }
            else if (effectiveChannel == "none")
            {
                ok = true;
            }
        }
        else if (IsSocialExecutorAction(action))
        {
            Player* target = ObjectAccessor::FindConnectedPlayer(
                ObjectGuid::Create<HighGuid::Player>(targetGuidLow));
            PlayerbotAI* ai = GET_PLAYERBOT_AI(bot);
            if (!ai || !target || !target->IsInWorld() || target->GetTeamId() != bot->GetTeamId())
            {
                RecordWorldActionResult(id, botGuidLow, targetGuidLow, action, "failed", "target_unavailable", "{}", followupPolicy);
            }
            else if (action == "gift_gold" || action == "social")
            {
                // Backward-compatible legacy rows: never allow 'social' to smuggle 'gold'.
                if (action == "social" && msg == "gold")
                {
                    RecordWorldActionResult(id, botGuidLow, targetGuidLow, action, "failed", "gold_disallowed_via_social", "{}", followupPolicy);
                }
                else
                {
                    std::string const legacyIntent = action == "gift_gold" ? "gold" : msg;
                    ok = ai->StartSocialPlan(target, id, legacyIntent);
                }
            }
            else
            {
                PlayerbotAI::SocialActionRequest req;
                req.outboxId = id;
                req.action = action;
                req.argsJson = actionArgs;
                req.followupPolicy = followupPolicy;
                req.voluntary = false;
                ok = ai->StartSocialAction(target, req);
                if (ok)
                    EmitAiSpeechAndEmote(bot, target, lang, replyChannel, msg, emoteText);
            }
        }
        else if (action == "loot_roll_pass")
        {
            Player* target = targetGuidLow ? ObjectAccessor::FindConnectedPlayer(
                ObjectGuid::Create<HighGuid::Player>(targetGuidLow)) : nullptr;
            PlayerbotAI* ai = GET_PLAYERBOT_AI(bot);
            if (!ai)
            {
                RecordWorldActionResult(id, botGuidLow, targetGuidLow, action, "failed", "no_bot_ai", "{}", followupPolicy);
            }
            else if (!bot->GetGroup() || !IsGroupedWithRealPlayer(bot)
                || (target && target->GetGroup() != bot->GetGroup()))
            {
                RecordWorldActionResult(id, botGuidLow, targetGuidLow, action, "failed", "not_in_same_group", "{}", followupPolicy);
            }
            else
            {
                uint32 const itemId = ExtractJsonUInt(actionArgs, "item_id");
                uint32 const ttlSec = ExtractJsonUInt(actionArgs, "ttl_sec");
                ai->RequestLootRollPass(itemId, ttlSec ? ttlSec : 30u);
                ok = true;
                EmitAiSpeechAndEmote(bot, target, lang, replyChannel, msg, emoteText);
                RecordWorldActionResult(id, botGuidLow, targetGuidLow, action, "succeeded", "roll_pass_armed",
                    Acore::StringFormat("{{\"item_id\":{}}}", itemId), followupPolicy);
            }
        }
        else if (action == "share_quest")
        {
            Player* target = targetGuidLow ? ObjectAccessor::FindConnectedPlayer(
                ObjectGuid::Create<HighGuid::Player>(targetGuidLow)) : nullptr;
            char const* failCode = nullptr;
            uint32 chosenQuestId = 0;
            if (!target || !target->IsInWorld() || target->GetTeamId() != bot->GetTeamId() || !bot->GetSession())
                failCode = "target_unavailable";
            else if (!bot->GetGroup() || target->GetGroup() != bot->GetGroup())
                failCode = "not_in_same_group";
            else if (bot->GetMapId() != target->GetMapId() || bot->GetDistance(target) > 100.0f)
                failCode = "target_too_far";
            else if (target->GetDivider())
                failCode = "target_busy_quest_share";
            else
            {
                uint32 const reqQuestId = ExtractJsonUInt(actionArgs, "quest_id");
                for (uint8 slot = 0; slot < MAX_QUEST_LOG_SIZE; ++slot)
                {
                    uint32 const logQuest = bot->GetQuestSlotQuestId(slot);
                    if (!logQuest || (reqQuestId != 0 && logQuest != reqQuestId))
                        continue;
                    Quest const* quest = sObjectMgr->GetQuestTemplate(logQuest);
                    if (!quest || !quest->HasFlag(QUEST_FLAGS_SHARABLE))
                        continue;
                    if (!target->SatisfyQuestStatus(quest, false)
                        || target->GetQuestStatus(logQuest) == QUEST_STATUS_COMPLETE
                        || !target->CanTakeQuest(quest, false)
                        || !target->SatisfyQuestLog(false))
                        continue;
                    chosenQuestId = logQuest;
                    break;
                }
                if (!chosenQuestId)
                {
                    failCode = "no_shareable_quest";
                }
                else
                {
                    WorldPacket pkt(CMSG_PUSHQUESTTOPARTY, 4);
                    pkt << chosenQuestId;
                    WorldPackets::Quest::PushQuestToParty pushQuest(std::move(pkt));
                    pushQuest.Read();
                    bot->GetSession()->HandlePushQuestToParty(pushQuest);
                    ok = true;
                }
            }
            if (ok)
            {
                EmitAiSpeechAndEmote(bot, target, lang, replyChannel, msg, emoteText);
                RecordWorldActionResult(id, botGuidLow, targetGuidLow, action, "succeeded", "quest_shared",
                    Acore::StringFormat("{{\"quest_id\":{}}}", chosenQuestId), followupPolicy);
            }
            else
            {
                RecordWorldActionResult(id, botGuidLow, targetGuidLow, action, "failed",
                    failCode ? failCode : "share_failed", "{}", followupPolicy);
            }
        }
        else if (action == "set_busy_lease")
        {
            PlayerbotAI* ai = GET_PLAYERBOT_AI(bot);
            if (!ai)
            {
                RecordWorldActionResult(id, botGuidLow, targetGuidLow, action, "failed", "no_bot_ai", "{}", followupPolicy);
            }
            else
            {
                uint32 const durationSec = ExtractJsonUInt(actionArgs, "duration_sec");
                ai->SetExternalBusyLease(durationSec);
                ok = true;
                RecordWorldActionResult(id, botGuidLow, targetGuidLow, action, "succeeded",
                    durationSec > 0 ? "busy_lease_set" : "busy_lease_cleared",
                    Acore::StringFormat("{{\"duration_sec\":{}}}", durationSec), followupPolicy);
            }
        }
        else if (action == "group_invite")
        {
            Player* target = ObjectAccessor::FindConnectedPlayer(
                ObjectGuid::Create<HighGuid::Player>(targetGuidLow));
            char const* failCode = nullptr;
            if (!target || !target->IsInWorld() || target->GetTeamId() != bot->GetTeamId() || !bot->GetSession())
                failCode = "target_unavailable";
            else if (target->GetGroup())
                failCode = "target_in_group";
            else if (target->GetGroupInvite())
                failCode = "invite_pending";
            else if (!bot->IsAlive() || bot->InBattleground() || bot->IsInCombat())
                failCode = "bot_busy";
            else if (bot->GetGroup() && bot->GetGroup()->IsFull())
                failCode = "group_full";
            else
            {
                WorldPacket invite(CMSG_GROUP_INVITE, target->GetName().size() + 5);
                invite << target->GetName() << uint32(0);
                bot->GetSession()->HandleGroupInviteOpcode(invite);
                Group* group = bot->GetGroup() ? bot->GetGroup() : bot->GetGroupInvite();
                ok = group && target->GetGroupInvite() == group;
                if (!ok)
                    failCode = "invite_failed";
            }
            if (ok)
            {
                EmitAiSpeechAndEmote(bot, target, lang, replyChannel, msg, emoteText);
                RecordWorldActionResult(id, botGuidLow, targetGuidLow, action, "succeeded", "invited", "{}", followupPolicy);
            }
            else
            {
                RecordWorldActionResult(id, botGuidLow, targetGuidLow, action, "failed", failCode ? failCode : "invite_failed", "{}", followupPolicy);
            }
        }
        else if (action == "guild_invite")
        {
            Player* target = ObjectAccessor::FindConnectedPlayer(
                ObjectGuid::Create<HighGuid::Player>(targetGuidLow));
            char const* failCode = nullptr;
            if (!target || !target->IsInWorld() || target->GetTeamId() != bot->GetTeamId() || !bot->GetSession())
                failCode = "target_unavailable";
            else if (target->GetGuildId())
                failCode = "target_in_guild";
            else if (target->GetGuildIdInvited())
                failCode = "invite_pending";
            else if (!bot->GetGuild())
                failCode = "bot_no_guild";
            else
            {
                bot->GetGuild()->HandleInviteMember(bot->GetSession(), target->GetName());
                ok = target->GetGuildIdInvited() == bot->GetGuildId();
                if (!ok)
                    failCode = "guild_invite_failed";
            }
            if (ok)
            {
                EmitAiSpeechAndEmote(bot, target, lang, replyChannel, msg, emoteText);
                RecordWorldActionResult(id, botGuidLow, targetGuidLow, action, "succeeded", "guild_invited", "{}", followupPolicy);
            }
            else
            {
                RecordWorldActionResult(id, botGuidLow, targetGuidLow, action, "failed", failCode ? failCode : "guild_invite_failed", "{}", followupPolicy);
            }
        }

        CharacterDatabase.Execute(
            "UPDATE llm_world_outbox SET status='{}', processed_at=NOW() WHERE id={}",
            ok ? "delivered" : "skipped", id);
    } while (rows->NextRow());
}

static void DeliverSoulcoreWorldOutbox()
{
    static time_t s_lastRun = 0;
    time_t now = time(nullptr);
    if (now == s_lastRun)
        return;
    s_lastRun = now;

    if (now - _lastOutboxExpireSweep >= 15)
    {
        _lastOutboxExpireSweep = now;
        CharacterDatabase.Execute(
            "UPDATE llm_world_outbox "
            "SET status = 'expired', processed_at = NOW() "
            "WHERE status = 'pending' "
            "AND deliver_at < DATE_SUB(NOW(), INTERVAL 90 SECOND)");
    }

    if (_worldOutboxQueryPending)
        return;

    _worldOutboxQueryPending = true;
    _worldOutboxQueries.AddCallback(
        CharacterDatabase.AsyncQuery(
            "SELECT id, action_type, reply_channel, bot_guid, target_guid, message, emote_text, action_args, followup_policy "
            "FROM llm_world_outbox "
            "WHERE status = 'pending' AND deliver_at <= NOW() "
            "ORDER BY priority ASC, id ASC LIMIT 6")
        .WithCallback([](QueryResult rows)
        {
            _worldOutboxQueryPending = false;
            ProcessSoulcoreWorldOutboxRows(std::move(rows));
        }));
}

static void DeliverFetchedChatterMessage(QueryResult result);
}

void ProcessLLMDeliveryAsyncCallbacks()
{
    _worldOutboxQueries.ProcessReadyCallbacks();
    _chatterDeliveryQueries.ProcessReadyCallbacks();
    _expiredSweepQueries.ProcessReadyCallbacks();
    _dropCleanupQueries.ProcessReadyCallbacks();
}

void ResetLLMDeliveryAsyncState()
{
    _handledWorldOutboxIds.clear();
    _claimedChatterMsgIds.clear();
    _retryBlockedMsgIds.clear();
    _retryCountByMsgId.clear();
    _lastOutboxExpireSweep = 0;
    _lastExpiredDeliverySweep = 0;
    _lastOutboxIdPrune = 0;
    _lastChatterIdPrune = 0;
}

void DeliverPendingMessagesImpl()
{
    ProcessLLMDeliveryAsyncCallbacks();

    time_t now = time(nullptr);
    for (auto it = _sceneOriginalFacings.begin();
         it != _sceneOriginalFacings.end();)
    {
        if (now - it->second.updatedAt > 120)
        {
            uint32 staleEventId = it->first.first;
            ScheduleSceneFacingResets(staleEventId, 0);
            it = _sceneOriginalFacings.begin();
        }
        else
            ++it;
    }

    if (!_expiredSweepPending && now - _lastExpiredDeliverySweep >= 15)
    {
        _lastExpiredDeliverySweep = now;
        _expiredSweepPending = true;
        _expiredSweepQueries.AddCallback(
            CharacterDatabase.AsyncQuery(
                "SELECT id FROM llm_chatter_messages "
                "WHERE delivered = 0 AND deliver_at < DATE_SUB(NOW(), INTERVAL 60 SECOND) "
                "ORDER BY id ASC LIMIT 500")
            .WithCallback([](QueryResult res)
            {
                _expiredSweepPending = false;
                if (sWorld->IsStopped() || !res)
                    return;
                std::string idList;
                do
                {
                    if (!idList.empty())
                        idList += ',';
                    idList += std::to_string((*res)[0].Get<uint64>());
                } while (res->NextRow());
                if (!idList.empty())
                {
                    CharacterDatabase.Execute(
                        "UPDATE llm_chatter_messages "
                        "SET delivered = 1, delivered_at = NOW(), "
                        "drop_reason = 'expired_before_delivery' "
                        "WHERE id IN ({}) AND delivered = 0",
                        idList);
                }
            }));
    }

    DeliverSoulcoreWorldOutbox();

    if (_chatterDeliveryQueryPending)
        return;

    // Rows due in the same second (a party conversation
    // clamped to one slot, or two producers) have no
    // defined order on deliver_at alone. m.id breaks the
    // tie in insertion order, which is sequence order
    // within one conversation.
    //
    // Proximity conversations are scheduled with
    // cumulative deliver_at gaps. If one line is
    // delivered late, gate the next line on the
    // previous line's actual delivered_at so the
    // conversation cannot bunch up afterward.
    char const* selectSql =
        (sLLMChatterConfig->_prioritySystemEnable
            && sLLMChatterConfig->_priorityDeliveryOrderEnable)
        ? "SELECT m.id, m.bot_guid, "
          "m.bot_name, m.message, "
          "m.channel, m.emote, m.action, "
          "m.npc_spawn_id, m.player_guid, "
          "m.sequence, m.event_id, e.zone_id, "
          "m.group_id, m.delivery_policy, "
          "m.delivery_reason, m.owner_subsystem, "
          "m.addressee_player_guid, "
          "m.addressee_bot_guid, "
          "m.addressee_npc_spawn_id, "
          "e.map_id, e.extra_data, e.event_type, "
          "e.subject_guid "
          "FROM llm_chatter_messages m "
          "LEFT JOIN llm_chatter_events e "
          "ON m.event_id = e.id "
          "WHERE m.delivered = 0 "
          "AND m.deliver_at <= NOW() "
          "AND (m.channel NOT IN ('say', 'msay') "
          "OR m.sequence = 0 "
          "OR NOT EXISTS ("
          "SELECT 1 FROM llm_chatter_messages p "
          "WHERE p.event_id = m.event_id "
          "AND p.sequence = m.sequence - 1 "
          "AND (p.delivered = 0 "
          "OR p.delivered_at IS NULL "
          "OR TIMESTAMPDIFF(SECOND, "
          "p.delivered_at, NOW()) < "
          "TIMESTAMPDIFF(SECOND, "
          "p.deliver_at, m.deliver_at)))) "
          "ORDER BY COALESCE(e.priority, 0) "
          "DESC, m.deliver_at ASC, m.id ASC LIMIT 1"
        : "SELECT m.id, m.bot_guid, m.bot_name, "
          "m.message, m.channel, m.emote, m.action, "
          "m.npc_spawn_id, m.player_guid, "
          "m.sequence, m.event_id, e.zone_id, "
          "m.group_id, m.delivery_policy, "
          "m.delivery_reason, m.owner_subsystem, "
          "m.addressee_player_guid, "
          "m.addressee_bot_guid, "
          "m.addressee_npc_spawn_id, "
          "e.map_id, e.extra_data, e.event_type, "
          "e.subject_guid "
          "FROM llm_chatter_messages m "
          "LEFT JOIN llm_chatter_events e "
          "ON m.event_id = e.id "
          "WHERE m.delivered = 0 "
          "AND m.deliver_at <= NOW() "
          "AND (m.channel NOT IN ('say', 'msay') "
          "OR m.sequence = 0 "
          "OR NOT EXISTS ("
          "SELECT 1 FROM llm_chatter_messages p "
          "WHERE p.event_id = m.event_id "
          "AND p.sequence = m.sequence - 1 "
          "AND (p.delivered = 0 "
          "OR p.delivered_at IS NULL "
          "OR TIMESTAMPDIFF(SECOND, "
          "p.delivered_at, NOW()) < "
          "TIMESTAMPDIFF(SECOND, "
          "p.deliver_at, m.deliver_at)))) "
          "ORDER BY m.deliver_at ASC, m.id ASC LIMIT 1";

    _chatterDeliveryQueryPending = true;
    _chatterDeliveryQueries.AddCallback(
        CharacterDatabase.AsyncQuery(selectSql)
        .WithCallback([](QueryResult result)
        {
            _chatterDeliveryQueryPending = false;
            DeliverFetchedChatterMessage(std::move(result));
        }));
}

namespace
{
static void DeliverFetchedChatterMessage(QueryResult result)
{
    if (!result || sWorld->IsStopped())
        return;

    time_t const now = time(nullptr);
    PruneTimestampMap(_claimedChatterMsgIds, now, _lastChatterIdPrune);
    PruneTimestampMap(_retryBlockedMsgIds, now, _lastChatterIdPrune);

    Field* fields = result->Fetch();
    uint32 messageId = fields[0].Get<uint32>();

    if (auto it = _claimedChatterMsgIds.find(messageId);
        it != _claimedChatterMsgIds.end() && it->second > now)
        return;
    if (auto it = _retryBlockedMsgIds.find(messageId);
        it != _retryBlockedMsgIds.end() && it->second > now)
        return;

    // Claim the row immediately in memory + async DB to prevent
    // double-delivery on the next poll tick even with multi-threaded DB workers.
    _claimedChatterMsgIds[messageId] = now + 120;
    CharacterDatabase.Execute(
        "UPDATE llm_chatter_messages "
        "SET delivered = 1, drop_reason = NULL "
        "WHERE id = {} AND delivered = 0",
        messageId);
    uint32 botGuid = fields[1].Get<uint32>();
    std::string botName =
        fields[2].Get<std::string>();
    std::string message =
        fields[3].Get<std::string>();
    std::string channel =
        fields[4].Get<std::string>();
    std::string emoteName =
        fields[5].IsNull()
            ? ""
            : fields[5].Get<std::string>();
    std::string actionText =
        fields[6].IsNull()
            ? ""
            : fields[6].Get<std::string>();
    uint32 npcSpawnId =
        fields[7].IsNull()
            ? 0
            : fields[7].Get<uint32>();
    uint32 playerGuid =
        fields[8].IsNull()
            ? 0
            : fields[8].Get<uint32>();
    uint32 sequence =
        fields[9].IsNull()
            ? 0
            : fields[9].Get<uint32>();
    uint32 eventId =
        fields[10].IsNull()
            ? 0
            : fields[10].Get<uint32>();
    uint32 eventZoneId =
        fields[11].IsNull()
            ? 0
            : fields[11].Get<uint32>();
    uint32 groupId =
        fields[12].IsNull()
            ? 0
            : fields[12].Get<uint32>();
    std::string deliveryPolicy =
        fields[13].IsNull()
            ? ""
            : fields[13].Get<std::string>();
    std::string deliveryReason =
        fields[14].IsNull()
            ? ""
            : fields[14].Get<std::string>();
    std::string ownerSubsystem =
        fields[15].IsNull()
            ? ""
            : fields[15].Get<std::string>();
    uint32 addresseePlayerGuid =
        fields[16].IsNull()
            ? 0
            : fields[16].Get<uint32>();
    uint32 addresseeBotGuid =
        fields[17].IsNull()
            ? 0
            : fields[17].Get<uint32>();
    uint32 addresseeNPCSpawnId =
        fields[18].IsNull()
            ? 0
            : fields[18].Get<uint32>();
    // m.action sits at index 6 here but not upstream, so the
    // event columns land one slot later than they do there.
    bool hasEventMapId = !fields[19].IsNull();
    uint32 eventMapId =
        !hasEventMapId
            ? 0
            : fields[19].Get<uint32>();
    std::string eventExtraData =
        fields[20].IsNull()
            ? ""
            : fields[20].Get<std::string>();
    uint32 eventInstanceId =
        ExtractJsonUInt(
            eventExtraData, "instance_id");
    std::string eventType =
        fields[21].IsNull()
            ? ""
            : fields[21].Get<std::string>();
    uint32 eventSubjectGuid =
        fields[22].IsNull()
            ? 0
            : fields[22].Get<uint32>();

    // Every return below ends this row for good, except the retry
    // at the end, which keeps the bot's reply hold.
    ReplyHoldDeliveryScope replyHold(botGuid, ExtractJsonUInt(
        eventExtraData, LLM_CHATTER_REPLY_HOLD_KEY));

    // ActionAsEmote disabled: fall back to the historical
    // inline "*action* text" rendering so the action is not
    // silently dropped for rows queued while it was on.
    if (!actionText.empty()
        && !sLLMChatterConfig->_actionAsEmote)
    {
        message = "*" + actionText + "* " + message;
        actionText.clear();
    }

    // Master General-channel toggle. If General chatter is
    // disabled, deliberately consume any already-queued General
    // rows instead of speaking them. The row was claimed
    // (delivered = 1) above, so returning here drops it without
    // retry — flipping LLMChatter.GeneralChannel.Enable = 0 via
    // .reload config takes effect immediately for pending rows.
    if (channel == "general"
        && !sLLMChatterConfig->_generalChannelEnable)
    {
        FinalizeDroppedMessage(
            messageId, eventId, sequence,
            eventType, "general_disabled");
        return;
    }

    // Master GroupChatter toggle. Party/raid channels are
    // shared by group, raid-boss, and BG chatter, so we gate
    // on owner_subsystem (the authoritative classifier set at
    // insert time) rather than channel. Group-owned rows are
    // consumed when group chatter is disabled; raid/bg rows
    // (tagged 'raid'/'bg') are untouched. Takes effect
    // immediately for pending rows via .reload config.
    if (ownerSubsystem == "group"
        && !sLLMChatterConfig->_useGroupChatter)
    {
        FinalizeDroppedMessage(
            messageId, eventId, sequence,
            eventType, "group_chatter_disabled");
        return;
    }

    // Master ProximityChatter toggle. Consume already-queued
    // proximity rows (open-world say/msay) when proximity
    // chatter is disabled, so flipping
    // LLMChatter.ProximityChatter.Enable = 0 via .reload
    // config takes effect immediately for pending rows too.
    if ((ownerSubsystem == "proximity"
            || ownerSubsystem == "boss_dialogue")
        && !sLLMChatterConfig->_proxChatterEnable)
    {
        FinalizeDroppedMessage(
            messageId, eventId, sequence,
            eventType, "proximity_chatter_disabled");
        return;
    }
    if (ownerSubsystem == "boss_dialogue"
        && !sLLMChatterConfig->_proxBossDialogueEnable)
    {
        FinalizeDroppedMessage(
            messageId, eventId, sequence,
            eventType, "boss_dialogue_disabled");
        return;
    }

    // Duel/PvP onlooker lines (LLMChatterProximityFight.cpp).
    // They are only ever bot proximity `say` rows; anything
    // else carrying fight_kind is dropped. Each row is
    // revalidated against the live duel instance, so a line
    // queued before a cancelled challenge, a finished duel,
    // or a rematch is never spoken late.
    bool fightRow =
        HasNonEmptyJsonString(eventExtraData, "fight_kind");
    if (fightRow)
    {
        if (ownerSubsystem != "proximity"
            || channel != "say")
        {
            FinalizeDroppedMessage(
                messageId, eventId, sequence,
                eventType, "fight_scene_channel");
            return;
        }
        if (!IsProximityFightLineStillValid(eventExtraData))
        {
            FinalizeDroppedMessage(
                messageId, eventId, sequence,
                eventType, "fight_scene_stale");
            return;
        }
    }

    // Need/Greed roll comments (LLMChatterGroupLootRoll.cpp)
    // only make sense while their roll is open and the bot is
    // still in that group with its vote; the last vote closes
    // the roll at once, often before the line is ready.
    if (eventType == "bot_group_loot_roll")
    {
        if (char const* reason =
                LootRollCommentDropReason(eventExtraData, botGuid))
        {
            FinalizeDroppedMessage(
                messageId, eventId, sequence,
                eventType, reason);
            return;
        }
    }

    // Master GuildChatter toggle. Consume already-queued
    // guild rows when guild chatter is disabled, so flipping
    // LLMChatter.GuildChatter.Enable = 0 takes effect
    // immediately for pending rows (otherwise the generic
    // retry path resets delivered = 0 and retries forever).
    if (ownerSubsystem == "guild"
        && !sLLMChatterConfig->_guildChatterEnable)
    {
        FinalizeDroppedMessage(
            messageId, eventId, sequence,
            eventType, "guild_chatter_disabled");
        return;
    }

    ObjectGuid guid =
        ObjectGuid::Create<HighGuid::Player>(
            botGuid);
    Player* bot =
        ObjectAccessor::FindPlayer(guid);

    if (bot)
    {
        WorldSession* session =
            bot->GetSession();
        if (session && session->PlayerLoading())
            bot = nullptr;
    }

    // Gate before facing, action, emote-only and every speech branch. The
    // event JSON is the original producer snapshot, never refreshed prose.
    std::string bgDrop = ValidateBGDelivery(bot, channel, ownerSubsystem,
        eventType, eventMapId, groupId, eventExtraData);
    if (!bgDrop.empty())
    {
        FinalizeDroppedMessage(messageId, eventId, sequence,
            eventType, bgDrop.c_str());
        return;
    }

    // Group awareness (LLMChatterGroupAwareness.cpp): a line written
    // for a grouped (or ungrouped) speaker is never spoken after that
    // speaker's group membership changed. The rest of the event is
    // cancelled, and a proximity scene it belongs to is closed so the
    // player's next /say is not routed to it.
    // Every proximity row checks its scene: a row of a closed scene
    // (an NPC line or an unchanged speaker's line committed after the
    // drop), or a reply continuing one, is never spoken.
    uint32 originSceneId = ownerSubsystem == "proximity"
            && eventType == "proximity_reply"
        ? ExtractJsonUInt(eventExtraData, "scene_id") : 0;
    if (ownerSubsystem == "proximity"
        && IsProximityRowInClosedScene(eventId, originSceneId))
    {
        FinalizeDroppedMessage(messageId, eventId, sequence,
            eventType, "scene_closed");
        return;
    }
    // Any event (General, transport, guild, proximity): a row
    // committed after an earlier line of its event was dropped for a
    // group change would answer an unheard line.
    if (eventId && LLMChatterGroupGuard::RowFollowsGroupDrop(
            eventExtraData, sequence))
    {
        FinalizeDroppedMessage(messageId, eventId, sequence,
            eventType, "cancelled_after_group_drop");
        return;
    }
    if (char const* groupDropReason =
            SpeakerGroupDropReason(eventExtraData, botGuid, bot))
    {
        FinalizeDroppedMessage(messageId, eventId, sequence,
            eventType, groupDropReason);
        if (ownerSubsystem == "proximity")
        {
            CloseProximityScene(eventId);
            CloseProximityScene(originSceneId);
        }
        return;
    }

    // A held follow-up answers what the whole group heard before it:
    // it is never spoken, or acted out, to an audience other than
    // that group (its speaker changed group or subgroup after it was
    // written or released). Only rows the bridge marked as held
    // follow-ups are bound this way.
    std::string const heldKey =
        std::string(LLM_CHATTER_CHAIN_HELD_KEY_PREFIX)
        + std::to_string(sequence);
    bool heldFollowUp = bot && eventId && sequence > 0
        && IsPartyChainEvent(eventType)
        && IsPartyHistoryRow(channel, ownerSubsystem, eventType)
        && ExtractJsonUInt(eventExtraData, heldKey.c_str()) == 1;
    if (LLMChatterHeard::DropHeldFollowUpBeforeSend(heldFollowUp,
            heldFollowUp && ReachesWholeRowGroup(bot, groupId, channel)))
    {
        FinalizeDroppedMessage(messageId, eventId, sequence,
            eventType, "audience_changed");
        return;
    }

    if (bot && eventSubjectGuid
        && IsFactionBoundReplyEvent(eventType))
    {
        Player* subject = ObjectAccessor::FindPlayer(
            ObjectGuid::Create<HighGuid::Player>(
                eventSubjectGuid));
        if (subject
            && subject->GetTeamId()
                != bot->GetTeamId())
        {
            FinalizeDroppedMessage(
                messageId, eventId, sequence,
                eventType, "faction_mismatch");
            return;
        }
    }

    // Guild filler rows give way to a live player conversation in
    // that guild (not to the login welcome).
    if (bot && ownerSubsystem == "guild"
        && deliveryPolicy == "filler"
        && WasGuildPlayerConversationRecent(
            bot->GetGuildId(),
            sLLMChatterConfig
                ->_guildPlayerIdleSuppressionSeconds))
    {
        FinalizeDroppedMessage(
            messageId, eventId, sequence,
            eventType, "guild_conversation_active");
        return;
    }

    // Only mark delivered after a successful
    // send (or if the bot is unavailable and
    // retrying would not help).
    bool sent = false;
    // Whether the free-text action has already been acted
    // out. A row that goes back on the queue must not play
    // it a second time on the next attempt.
    bool actionEmitted = false;
    bool botUnavailable =
        (channel == "msay" || channel == "myell")
            ? false
            : !bot || !bot->IsInWorld();
    std::string dropReason = botUnavailable
        ? "speaker_unavailable" : "";

    // A General or Guild line can outlive its speaker's bot session
    // (an alt relogged under client control, or as a self-bot) or
    // LLMChatter.AltBots.Enable (.reload config). Re-check the
    // speaker rule so a line never goes out in a real player's name.
    char const* speakerDrop = nullptr;
    if (!botUnavailable
        && (channel == "general" || channel == "guild")
        && !IsChatterSpeakerAllowed(bot, &speakerDrop))
    {
        bot = nullptr;
        botUnavailable = true;
        dropReason = speakerDrop;
    }

    // A meet greeting is only spoken while the guildmate is still
    // close, visible and in line of sight, and both are still in the
    // guild they met as.
    uint32 meetGuildId = eventType == "guild_meet_greeting"
        ? ExtractJsonUInt(eventExtraData, "guild_id") : 0;
    if (eventType == "guild_meet_greeting" && channel == "say")
    {
        if (char const* meetDrop =
                CheckMeetGreetingDelivery(bot, playerGuid, meetGuildId))
        {
            if (DeferMeetGreeting(messageId, meetDrop))
            {
                replyHold.Keep();
                return;
            }
            LOG_INFO("module",
                "LLMChatter: guild_meet_greeting message {} "
                "(event {}) dropped: {}",
                messageId, eventId, meetDrop);
            FinalizeDroppedMessage(
                messageId, eventId, sequence,
                eventType, meetDrop);
            SettleMeetGreetingFollowUp(eventId, false);
            return;
        }
    }
    // The Guild follow-up goes to bot->GetGuild(): never to a guild
    // other than the one the meeting was about.
    if (eventType == "guild_meet_greeting" && channel == "guild"
        && bot && bot->GetGuildId() != meetGuildId)
    {
        LOG_INFO("module",
            "LLMChatter: guild_meet_greeting follow-up {} "
            "(event {}) dropped: meet_guild_changed",
            messageId, eventId);
        FinalizeDroppedMessage(
            messageId, eventId, sequence,
            eventType, "meet_guild_changed");
        return;
    }
    // Open-world PvP lines only reach the guild or zone they were
    // written for, while a real player there can read them.
    if (bot && IsPvpReactionEvent(eventType))
    {
        if (char const* pvpDrop = CheckPvpReactionDelivery(
                bot, eventType,
                ExtractJsonUInt(eventExtraData, "guild_id"),
                eventZoneId))
        {
            LOG_INFO("module",
                "LLMChatter: {} message {} (event {}) dropped: {}",
                eventType, messageId, eventId, pvpDrop);
            FinalizeDroppedMessage(
                messageId, eventId, sequence,
                eventType, pvpDrop);
            return;
        }
    }

    ObjectGuid playerObjGuid =
        ObjectGuid::Create<HighGuid::Player>(
            playerGuid);
    Player* anchorPlayer =
        ObjectAccessor::FindPlayer(playerObjGuid);

    bool proximityLocal =
        ownerSubsystem == "proximity"
        && (channel == "say" || channel == "msay");
    float proximityRadius = static_cast<float>(
        std::max(
            sLLMChatterConfig->_proxChatterScanRadius,
            sLLMChatterConfig
                ->_proxChatterPlayerSayScanRadius));
    if (proximityLocal)
    {
        // A duellist anchor may still be in duel combat; the
        // fight-anchor rule allows only that combat.
        uint32 fightOpponentGuid = fightRow
            ? ExtractJsonUInt(
                eventExtraData, "fight_opponent_guid")
            : 0;
        bool anchorEligible = fightOpponentGuid
            ? IsProximityFightAnchorEligible(
                anchorPlayer, fightOpponentGuid)
            : IsProximityAnchorEligible(anchorPlayer);
        bool anchorValid =
            anchorEligible
            && (!hasEventMapId
                || anchorPlayer->GetMapId()
                    == eventMapId)
            && (!eventInstanceId
                || (anchorPlayer->GetMap()
                    && anchorPlayer->GetMap()
                           ->GetInstanceId()
                        == eventInstanceId));
        if (anchorValid && eventExtraData.find("screenshot_token")
            != std::string::npos)
        {
            proximityRadius = sLLMChatterConfig->_proxChatterScanRadius;
            anchorValid = IsScreenshotProximityCurrent(
                anchorPlayer, eventExtraData);
        }
        if (!anchorValid)
        {
            bot = nullptr;
            anchorPlayer = nullptr;
            botUnavailable = true;
            dropReason = "anchor_player_invalid";
        }
        else if (channel == "say"
            && !IsProximityPlayerbotEligible(
                anchorPlayer, bot, proximityRadius, true))
        {
            bot = nullptr;
            botUnavailable = true;
            dropReason = "speaker_ineligible";
        }
    }

    Unit* explicitAddressee = nullptr;
    if (anchorPlayer && anchorPlayer->IsInWorld())
    {
        if (addresseePlayerGuid
            == anchorPlayer->GetGUID().GetCounter())
        {
            explicitAddressee = anchorPlayer;
        }
        else if (addresseeNPCSpawnId)
        {
            explicitAddressee = FindCreatureBySpawnId(
                anchorPlayer->GetMap(),
                addresseeNPCSpawnId);
        }
        else if (addresseeBotGuid)
        {
            ObjectGuid addresseeGuid =
                ObjectGuid::Create<HighGuid::Player>(
                    addresseeBotGuid);
            Player* addresseeBot =
                ObjectAccessor::FindPlayer(addresseeGuid);
            if (addresseeBot && addresseeBot->IsInWorld()
                && addresseeBot->GetMap()
                    == anchorPlayer->GetMap())
            {
                explicitAddressee = addresseeBot;
            }
        }
    }

    if (bot && bot->IsInWorld())
    {
        if (PlayerbotAI* ai =
                GET_PLAYERBOT_AI(bot))
        {
            Player* emoteTarget = nullptr;
            if (channel == "party" || channel == "raid")
            {
                Group* grp = bot->GetGroup();
                if (grp)
                {
                    emoteTarget = FindMentionedMember(
                        bot, grp, message);
                    if (emoteTarget
                        && !emoteTarget->IsInWorld())
                        emoteTarget = nullptr;
                }
            }

            if (sLLMChatterConfig->_facingEnable
                && !bot->IsInCombat()
                && IsSafeForChatterFacing(bot))
            {
                bool faced = false;

                if (explicitAddressee
                    && explicitAddressee != bot
                    && explicitAddressee->IsAlive())
                {
                    bot->SetFacingToObject(
                        explicitAddressee);
                    faced = true;
                }

                if (!faced && eventId > 0)
                {
                    QueryResult evRes =
                        CharacterDatabase.Query(
                            "SELECT target_entry"
                            ", target_guid "
                            "FROM "
                            "llm_chatter_events "
                            "WHERE id = {}",
                            eventId);
                    if (evRes)
                    {
                        Field* ef =
                            evRes->Fetch();
                        uint32 tEntry =
                            ef[0].Get<uint32>();
                        uint32 tGuid =
                            ef[1].Get<uint32>();
                        if (tEntry > 0)
                        {
                            float range =
                                static_cast<float>(
                                    sLLMChatterConfig
                                        ->_nearbyObjectScanRadius);
                            // tGuid encodes creature vs GO:
                            // non-zero = creature entry
                            // (not an instance GUID).
                            WorldObject* target =
                                (tGuid > 0)
                                ? static_cast<
                                    WorldObject*>(
                                    bot->FindNearestCreature(
                                        tEntry,
                                        range))
                                : static_cast<
                                    WorldObject*>(
                                    bot->FindNearestGameObject(
                                        tEntry,
                                        range));
                            if (target)
                            {
                                bot->SetFacingToObject(
                                    target);
                                faced = true;
                            }
                        }
                    }
                }

                if (!faced
                    && channel == "say"
                    && anchorPlayer
                    && anchorPlayer->IsInWorld())
                {
                    if (sequence > 0 && eventId > 0)
                    {
                        QueryResult prevRes =
                            CharacterDatabase.Query(
                                "SELECT bot_guid,"
                                " npc_spawn_id"
                                " FROM llm_chatter_messages"
                                " WHERE event_id = {}"
                                " AND sequence = {}"
                                " LIMIT 1",
                                eventId, sequence - 1);
                        if (prevRes)
                        {
                            Field* pf = prevRes->Fetch();
                            uint32 prevBotGuid =
                                pf[0].IsNull()
                                    ? 0
                                    : pf[0].Get<uint32>();
                            uint32 prevNpcSpawnId =
                                pf[1].IsNull()
                                    ? 0
                                    : pf[1].Get<uint32>();
                            if (prevNpcSpawnId)
                            {
                                Creature* prevCreature =
                                    FindCreatureBySpawnId(
                                        anchorPlayer->GetMap(),
                                        prevNpcSpawnId);
                                if (prevCreature)
                                {
                                    bot->SetFacingToObject(
                                        prevCreature);
                                    faced = true;
                                }
                            }
                            else if (prevBotGuid)
                            {
                                ObjectGuid prevGuid =
                                    ObjectGuid::Create
                                        <HighGuid::Player>(
                                            prevBotGuid);
                                Player* prevBot =
                                    ObjectAccessor
                                        ::FindPlayer(
                                            prevGuid);
                                if (prevBot
                                    && prevBot->IsInWorld())
                                {
                                    bot->SetFacingToObject(
                                        prevBot);
                                    faced = true;
                                }
                            }
                        }
                    }

                    if (!faced)
                    {
                        bot->SetFacingToObject(
                            anchorPlayer);
                        faced = true;
                    }
                }

                if (!faced
                    && (channel == "party"
                        || channel == "raid"))
                {
                    if (emoteTarget)
                    {
                        bot->SetFacingToObject(
                            emoteTarget);
                        faced = true;
                    }
                }

                if (!faced
                    && (channel == "party"
                        || channel == "raid"))
                {
                    Group* grp = bot->GetGroup();
                    if (grp)
                    {
                        Player* nearest = nullptr;
                        float bestDist = 1e9f;
                        for (auto const& ref :
                            grp->GetMemberSlots())
                        {
                            if (ref.guid
                                == bot->GetGUID())
                                continue;

                            Player* p =
                                ObjectAccessor
                                    ::FindPlayer(
                                        ref.guid);
                            if (!p
                                || !p->IsInWorld()
                                || IsPlayerBot(p)
                                || p->GetMapId()
                                    != bot->GetMapId())
                                continue;

                            float d =
                                bot->GetDistance(p);
                            if (d < bestDist)
                            {
                                bestDist = d;
                                nearest = p;
                            }
                        }

                        if (nearest)
                        {
                            bot->SetFacingToObject(
                                nearest);
                            faced = true;
                        }
                    }
                }
            }

            std::string processedMessage =
                ConvertAllLinks(message);

            // Free-text action goes out as an emote just
            // ahead of the speech, so the log reads
            // "Bot scans the treeline" then the spoken line.
            //
            // Called at each send site rather than once up
            // front. The ordering matters, but so does not
            // acting out a line that is never spoken: a yell
            // from a dead or relocated bot is withheld and
            // retried, and an action broadcast ahead of that
            // decision would replay on every attempt.
            //
            // Deliberately Unit:: and not Player::TextEmote.
            // The Player override sends CHAT_MSG_EMOTE, whose
            // packet carries only the sender GUID and leaves
            // the client to resolve the name, which it fails
            // to do for bots — the emote renders with no name
            // at all. Unit::TextEmote sends
            // CHAT_MSG_MONSTER_EMOTE, one of the types
            // BuildChatPacket serialises the sender name into.
            // See BuildEmoteLine for why the "%s" matters.
            //
            // Proximity based either way: on party/raid/guild/
            // General only players near the bot see it.
            auto emitAction = [&]()
            {
                // Real players automatically drop <AFK> when sending a message
                if (bot->isAFK())
                    bot->ToggleAFK();

                if (actionEmitted || actionText.empty())
                    return;

                bot->Unit::TextEmote(
                    BuildEmoteLine(actionText));
                actionEmitted = true;
            };

            // An action never rides along with an empty
            // spoken line (split_action_prefix leaves a
            // pure-action message intact), so the emote-only
            // path below has nothing to act out.
            bool emoteOnly = processedMessage.empty()
                && !emoteName.empty()
                && (channel == "say"
                    || (channel == "party"
                        && bot->GetGroup()));
            if (emoteOnly)
            {
                bool bgEmoteBlocked =
                    (channel == "battleground"
                        || (channel == "party"
                            && bot->GetBattleground()))
                    && !IsBGAllowedEmote(emoteName);
                if (bgEmoteBlocked)
                {
                    botUnavailable = true;
                    dropReason = "bg_emote_blocked";
                }
                else
                {
                    uint32 textEmoteId =
                        GetTextEmoteId(emoteName);
                    if (textEmoteId)
                    {
                        std::string emoteTargetName =
                            explicitAddressee
                                ? explicitAddressee->GetName()
                                : (emoteTarget
                                    ? emoteTarget->GetName()
                                    : "");
                        if (emoteName == "talk"
                            && emoteTargetName.empty())
                        {
                            PlayUnitTextEmoteAnimation(
                                bot, textEmoteId);
                        }
                        else
                        {
                            SendBotTextEmote(
                                bot, textEmoteId,
                                emoteTargetName);
                        }
                        sent = true;
                    }
                    else
                    {
                        botUnavailable = true;
                        dropReason = "invalid_emote";
                    }
                }
            }
            else if (channel == "party")
            {
                // No group leaves the row unsent for a retry,
                // and the action must not play ahead of speech
                // that never goes out. With a group, SayToParty
                // cannot fail.
                Group* grp = bot->GetGroup();
                if (grp && grp->isRaidGroup())
                {
                    emitAction();
                    SendPartyMessageInstant(
                        bot, grp, processedMessage,
                        "");
                    sent = true;
                }
                else if (grp)
                {
                    emitAction();
                    sent = ai->SayToParty(
                        processedMessage);
                }
            }
            else if (channel == "raid")
            {
                Group* grp = bot->GetGroup();
                if (grp)
                {
                    emitAction();

                    WorldPacket data;
                    ChatHandler::BuildChatPacket(
                        data,
                        CHAT_MSG_RAID,
                        bot->GetTeamId()
                                == TEAM_ALLIANCE
                            ? LANG_COMMON
                            : LANG_ORCISH,
                        bot, nullptr,
                        processedMessage);
                    grp->BroadcastPacket(
                        &data, false);
                    sent = true;
                }
            }
            else if (channel == "battleground")
            {
                Group* grp = bot->GetGroup();
                if (grp)
                {
                    emitAction();

                    WorldPacket data;
                    ChatHandler::BuildChatPacket(
                        data,
                        CHAT_MSG_BATTLEGROUND,
                        bot->GetTeamId()
                                == TEAM_ALLIANCE
                            ? LANG_COMMON
                            : LANG_ORCISH,
                        bot, nullptr,
                        processedMessage);
                    grp->BroadcastPacket(
                        &data, false);
                    sent = true;
                }
            }
            else if (channel == "say")
            {
                emitAction();
                sent = ai->Say(processedMessage);
            }
            else if (channel == "guild")
            {
                // The master-toggle guard above already
                // consumes guild rows when the feature is
                // off, so we only reach here when enabled.
                Guild* guild = bot->GetGuild();
                WorldSession* session =
                    bot->GetSession();

                // Guild news queued before the player started
                // talking must not land in the conversation.
                if (guild && IsGuildNewsEventType(eventType)
                    && WasGuildPlayerInteractionRecent(
                        guild->GetId(),
                        sLLMChatterConfig
                            ->_guildPlayerIdleSuppressionSeconds))
                {
                    botUnavailable = true;
                    dropReason = "guild_player_active";
                }
                else if (guild && session)
                {
                    emitAction();
                    guild->BroadcastToGuild(
                        session, false,
                        processedMessage.c_str(),
                        LANG_UNIVERSAL);
                    sent = true;
                }
                else
                {
                    // a missing guild/session is not
                    // transient -> do not retry forever.
                    botUnavailable = true;
                }
            }
            else if (channel == "yell")
            {
                if (!bot->IsAlive())
                {
                }
                else if (eventZoneId
                    && bot->GetZoneId()
                        != eventZoneId)
                {
                }
                else
                {
                    emitAction();
                    sent = ai->Yell(
                        processedMessage);
                }
            }
            else
            {
                // Force-enroll the bot in the
                // correct General channel before
                // sending. Bots selected by Python
                // may never have been enrolled if
                // they spawned in the zone without
                // a zone change.
                EnsureBotInGeneralChannel(bot);

                ChannelMgr* cMgr =
                    ChannelMgr::forTeam(
                        bot->GetTeamId());
                std::string exactName =
                    GetGeneralChannelName(
                        bot->GetZoneId());
                // Zone data is static: an unresolvable
                // name stays unresolvable, so drop the
                // row instead of retrying it forever.
                if (exactName.empty())
                {
                    LOG_WARN("module",
                        "LLMChatter: General message {} "
                        "dropped: no channel name for "
                        "zone {}",
                        messageId, bot->GetZoneId());
                    botUnavailable = true;
                    dropReason =
                        "general_channel_unresolved";
                }
                else if (cMgr)
                {
                    for (auto const& [k, ch] :
                        cMgr->GetChannels())
                    {
                        if (!ch)
                            continue;
                        if (ch->GetName()
                            != exactName)
                            continue;
                        if (!IsPlayerInChannel(
                                bot, ch))
                            continue;

                        emitAction();
                        ch->Say(
                            bot->GetGUID(),
                            processedMessage
                                .c_str(),
                            LANG_UNIVERSAL);
                        sent = true;
                        break;
                    }
                }
            }

            if (sent
                && !emoteOnly
                && !emoteName.empty()
                && channel != "general"
                && channel != "yell")
            {
                if (!((channel == "battleground"
                        || (channel == "party"
                            && bot->GetBattleground()))
                        && !IsBGAllowedEmote(
                            emoteName)))
                {
                    uint32 textEmoteId =
                        GetTextEmoteId(emoteName);
                    if (textEmoteId)
                    {
                        std::string emoteTargetName =
                            explicitAddressee
                                ? explicitAddressee->GetName()
                                : (emoteTarget
                                    ? emoteTarget->GetName()
                                    : "");
                        if (emoteName == "talk"
                            && emoteTargetName.empty())
                        {
                            PlayUnitTextEmoteAnimation(
                                bot, textEmoteId);
                        }
                        else
                        {
                            SendBotTextEmote(
                                bot, textEmoteId,
                                emoteTargetName);
                        }
                    }
                }
            }
        }
    }
    else if (channel == "msay"
        && anchorPlayer
        && anchorPlayer->IsInWorld())
    {
        Creature* speaker = FindCreatureBySpawnId(
            anchorPlayer->GetMap(), npcSpawnId);
        bool speakerUnavailable =
            !IsProximityNPCEligible(
                anchorPlayer, speaker,
                proximityRadius);
        if (speakerUnavailable)
        {
            botUnavailable = true;
            dropReason = "npc_speaker_unavailable";
        }
        else
        {
            float originalOrientation =
                speaker->GetOrientation();
            SceneFacingKey facingKey = {
                eventId, npcSpawnId,
            };
            bool facingApplied = false;
            if (sLLMChatterConfig->_facingEnable
                && IsSafeForChatterFacing(speaker))
            {
                if (eventId
                    && sLLMChatterConfig
                        ->_proxChatterFacingResetDelay > 0)
                {
                    auto inserted =
                        _sceneOriginalFacings.emplace(
                            facingKey,
                            SceneFacingState{
                                originalOrientation,
                                now,
                                playerGuid});
                    originalOrientation = inserted.first
                        ->second.orientation;
                    inserted.first->second.updatedAt = now;
                }
                bool faced = false;
                if (explicitAddressee
                    && explicitAddressee != speaker
                    && explicitAddressee->IsAlive())
                {
                    speaker->SetFacingToObject(
                        explicitAddressee);
                    faced = true;
                    facingApplied = true;
                }
                if (!faced && sequence > 0 && eventId > 0)
                {
                    QueryResult prevRes =
                        CharacterDatabase.Query(
                            "SELECT bot_guid,"
                            " npc_spawn_id"
                            " FROM llm_chatter_messages"
                            " WHERE event_id = {}"
                            " AND sequence = {}"
                            " LIMIT 1",
                            eventId, sequence - 1);
                    if (prevRes)
                    {
                        Field* pf = prevRes->Fetch();
                        uint32 prevBotGuid =
                            pf[0].IsNull()
                                ? 0
                                : pf[0].Get<uint32>();
                        uint32 prevNpcSpawnId =
                            pf[1].IsNull()
                                ? 0
                                : pf[1].Get<uint32>();
                        if (prevNpcSpawnId)
                        {
                            Creature* prevCreature =
                                FindCreatureBySpawnId(
                                    anchorPlayer->GetMap(),
                                    prevNpcSpawnId);
                            if (prevCreature)
                            {
                                speaker->SetFacingToObject(
                                    prevCreature);
                                faced = true;
                                facingApplied = true;
                            }
                        }
                        else if (prevBotGuid)
                        {
                            ObjectGuid prevGuid =
                                ObjectGuid::Create
                                    <HighGuid::Player>(
                                        prevBotGuid);
                            Player* prevBot =
                                ObjectAccessor
                                    ::FindPlayer(
                                        prevGuid);
                            if (prevBot
                                && prevBot->IsInWorld())
                            {
                                speaker->SetFacingToObject(
                                    prevBot);
                                faced = true;
                                facingApplied = true;
                            }
                        }
                    }
                }

                if (!faced)
                {
                    speaker->SetFacingToObject(
                        anchorPlayer);
                    facingApplied = true;
                }
            }
            std::string msayMessage =
                ConvertAllLinks(message);

            // Same ordering and same CHAT_MSG_MONSTER_EMOTE
            // as the bot path; Creature does not override
            // TextEmote, so this is already the Unit version.
            // Reached only once the speaker has passed
            // eligibility, and the Say below cannot fail, so
            // there is nothing here to retry into.
            if (!actionText.empty())
            {
                speaker->TextEmote(
                    BuildEmoteLine(actionText));
                actionEmitted = true;
            }

            bool msayEmoteOnly =
                msayMessage.empty()
                && !emoteName.empty();
            if (!msayMessage.empty())
            {
                speaker->Say(
                    msayMessage, LANG_UNIVERSAL);
                sent = true;
            }

            if (!emoteName.empty())
            {
                uint32 textEmoteId =
                    GetTextEmoteId(emoteName);
                if (textEmoteId)
                {
                    std::string targetName =
                        explicitAddressee
                            ? explicitAddressee->GetName()
                            : anchorPlayer->GetName();
                    SendUnitTextEmote(
                        speaker, textEmoteId,
                        targetName);
                    sent = true;
                }
                else if (msayEmoteOnly)
                {
                    botUnavailable = true;
                    dropReason = "invalid_emote";
                }
            }

            if (sLLMChatterConfig
                    ->_proxChatterFacingResetDelay > 0)
            {
                bool hasLaterLine = false;
                if (eventId)
                {
                    QueryResult laterLine =
                        CharacterDatabase.Query(
                        "SELECT 1 FROM llm_chatter_messages "
                        "WHERE event_id = {} AND sequence > {} "
                        "AND delivered = 0 LIMIT 1",
                        eventId, sequence);
                    hasLaterLine = static_cast<bool>(laterLine);
                }
                if (!hasLaterLine && eventId)
                {
                    ScheduleSceneFacingResets(
                        eventId,
                        sLLMChatterConfig
                            ->_proxChatterFacingResetDelay);
                }
                else if (!hasLaterLine && facingApplied)
                {
                    speaker->m_Events.AddEvent(
                        new DelayedNPCFacingResetEvent(
                            playerObjGuid,
                            npcSpawnId,
                            originalOrientation),
                        speaker->m_Events.CalculateTime(
                            sLLMChatterConfig
                                    ->_proxChatterFacingResetDelay
                                * IN_MILLISECONDS));
                }
            }
        }
    }

    else if (channel == "myell"
        && ownerSubsystem == "boss_dialogue"
        && anchorPlayer
        && anchorPlayer->IsInWorld())
    {
        bool anchorValid =
            IsProximityAnchorEligible(anchorPlayer)
            && (!hasEventMapId
                || anchorPlayer->GetMapId() == eventMapId)
            && (!eventInstanceId
                || (anchorPlayer->GetMap()
                    && anchorPlayer->GetMap()->GetInstanceId()
                        == eventInstanceId));
        Creature* speaker = anchorValid
            ? FindCreatureBySpawnId(
                anchorPlayer->GetMap(), npcSpawnId)
            : nullptr;
        bool speakerUnavailable =
            !anchorValid
            || !IsBossDialogueSpeakerEligible(
                anchorPlayer,
                speaker,
                static_cast<float>(
                    sLLMChatterConfig
                        ->_proxBossApproachMaxRadius));
        if (speakerUnavailable)
        {
            botUnavailable = true;
            dropReason = "boss_speaker_unavailable";
        }
        else
        {
            speaker->Yell(
                ConvertAllLinks(message),
                LANG_UNIVERSAL);
            sent = true;
        }
    }

    if (sent && eventId > 0
        && playerGuid > 0
        && (channel == "say" || channel == "msay"))
    {
        bool replyEligible = true;
        QueryResult pendingRes =
            CharacterDatabase.Query(
                "SELECT 1 FROM llm_chatter_messages "
                "WHERE event_id = {} "
                "AND sequence > {} "
                "AND delivered = 0 LIMIT 1",
                eventId, sequence);
        if (pendingRes)
            replyEligible = false;

        std::string deliveredContext = message;
        if (deliveredContext.empty()
            && !emoteName.empty())
        {
            deliveredContext = std::string(
                "[performed /") + emoteName + "]";
        }
        RecordDeliveredProximityLine(
            eventId,
            playerGuid,
            eventZoneId,
            eventMapId,
            eventInstanceId,
            channel == "say" ? botGuid : 0,
            channel == "msay" ? npcSpawnId : 0,
            replyEligible,
            botName,
            deliveredContext);
    }

    if (sent && channel == "party")
    {
        uint32 gateGroupId = groupId;
        if (gateGroupId == 0 && bot)
        {
            if (Group* grp = bot->GetGroup())
                gateGroupId = grp->GetGUID().GetCounter();
        }

        RecordPartyChatGateActivity(
            gateGroupId,
            deliveryPolicy.empty()
                ? "contextual" : deliveryPolicy,
            deliveryReason.empty()
                ? "party_delivery" : deliveryReason);
    }

    if (sent && channel == "guild" && bot)
    {
        RecordDeliveredGuildLine(
            bot->GetGuildId(),
            eventId,
            botGuid,
            botName,
            message);
    }

    // Party history holds only speech the whole group heard, written
    // when it was heard (the bridge no longer writes queued lines).
    // Only the spoken text counts: a free-text action or an emote-only
    // send is a local text emote that party members elsewhere never
    // see. (With ActionAsEmote off the action is part of the spoken
    // message and so part of what was heard.)
    bool partyRow = sent && bot && groupId
        && IsPartyHistoryRow(channel, ownerSubsystem, eventType);
    bool partyChainLine = partyRow && eventId
        && IsPartyChainEvent(eventType);
    bool partyHeard = partyRow
        && LLMChatterHeard::CountsAsHeard(sent, !message.empty(),
            ReachesWholeRowGroup(bot, groupId, channel));
    if (partyHeard)
        RecordGroupHistoryLine(
            groupId, botGuid, botName, true,
            message, time(nullptr));
    if (partyChainLine)
        SettlePartyChainAfterSend(eventId, sequence, partyHeard);

    if (sent)
    {
        _retryCountByMsgId.erase(messageId);
        // A party row keeps its group_id only when that whole group
        // heard it, so readers of delivered rows by group (group
        // awareness) see exactly the attribution history got.
        CharacterDatabase.Execute(
            "UPDATE llm_chatter_messages "
            "SET delivered = 1, "
            "delivered_at = NOW(), "
            "drop_reason = NULL{} "
            "WHERE id = {}",
            partyRow && !partyHeard ? ", group_id = NULL" : "",
            messageId);
        if (partyChainLine)
            ReleaseOrCancelPartyChain(
                eventId, sequence, partyHeard);
    }
    else if (botUnavailable)
    {
        _retryCountByMsgId.erase(messageId);
        FinalizeDroppedMessage(
            messageId, eventId, sequence,
            eventType,
            dropReason.empty()
                ? "speaker_unavailable"
                : dropReason.c_str());
    }
    else
    {
        // Unclaim and reschedule for retry up to 5 attempts; cap prevents infinite queue loops.
        uint8& retries = _retryCountByMsgId[messageId];
        if (++retries > 5)
        {
            _retryCountByMsgId.erase(messageId);
            FinalizeDroppedMessage(
                messageId, eventId, sequence,
                eventType, "max_retries_exceeded");
        }
        else
        {
            if (_retryCountByMsgId.size() > 1024)
                _retryCountByMsgId.clear();
            replyHold.Keep();
            _claimedChatterMsgIds.erase(messageId);
            _retryBlockedMsgIds[messageId] = now + 5;
            if (actionEmitted)
            {
                CharacterDatabase.Execute(
                    "UPDATE llm_chatter_messages "
                    "SET action = NULL "
                    "WHERE id = {}",
                    messageId);
            }

            CharacterDatabase.Execute(
                "UPDATE llm_chatter_messages "
                "SET delivered = 0, "
                "drop_reason = NULL, "
                "deliver_at = DATE_ADD("
                "NOW(), INTERVAL 5 SECOND) "
                "WHERE id = {}",
                messageId);
        }
    }

    // After the greeting row is final, so the bridge can tell whether
    // a follow-up it holds still needs settling.
    if (eventType == "guild_meet_greeting" && channel == "say"
        && (sent || botUnavailable))
        SettleMeetGreetingFollowUp(eventId, sent);
}
} // namespace
