/**
 * CustomSlop mechanics - makes CustomSlop stats that the game only honours for one class or one
 * weapon type actually work on the CustomSlop weapons that carry them (user 2026-12-01: "inventory
 * stats ... applied as a joke or mis-roll ... so that they can actually function").
 *
 * Which weapon carries what is written by CustomSlop's apply step into
 * addons/sourcemod/configs/customslop/mechanics.cfg:
 *
 *   "customslop_mechanics"
 *   {
 *       "26114" { "air_dash" "1" }
 *       "26170" { "scattergun_knockback" "1" }
 *   }
 *
 * Mechanics (evidence: Source SDK 2013 TF2 code, src/game/shared/tf, and TF2C's tf2c-src):
 *
 *  - air_dash N ("Grants Triple Jump while deployed", attribute class air_dash_count).
 *    CTFGameMovement::CheckJumpButton calls AirDash() in mid-air only if CTFPlayer::CanAirDash()
 *    (tf_player_shared.cpp): Scouts, OR anyone in TF_COND_HALLOWEEN_SPEED_BOOST (72). That check and
 *    AirDash() are SHARED (client-predicted) movement code, and m_iAirDash is a predicted, networked
 *    field. So instead of pushing the player from the server (1.0.0: an unpredicted, jittery
 *    lateral shove), the plugin gives non-Scouts condition 72 while the weapon is ACTIVE and air
 *    dashes are left, and the engine performs the real Scout air dash on both server and client:
 *    same velocity (AirDash: wish direction + 268.33 up), same jump animation event, same sound.
 *    - count: condition 72 skips the dash count, so the plugin removes it as soon as m_iAirDash
 *      reaches 1 + N (a Scout's base dash + N, so "Triple Jump" = 2 air jumps) and adds it back
 *      when m_iAirDash returns to 0 on landing.
 *    - side effects of 72 (CTFPlayerShared::OnAddHalloweenSpeedBoost): TF_COND_SPEED_BOOST (32)
 *      and three player attributes (halloween reload time decreased, halloween fire rate bonus,
 *      halloween increased jump height) are neutralised (set to 1.0) in the same tick, so they never reach a
 *      client. Removing 72 also removes condition 32 (OnRemoveHalloweenSpeedBoost): a speed boost
 *      the player had from elsewhere is put back with its remaining time.
 *    Scouts are left to the engine.
 *  - scattergun_knockback ("Deals knockback to victims and yourself", set_scattergun_has_knockback):
 *    the engine only reads it on scatterguns (tf_weapon_shotgun.cpp CTFScatterGun). On any other
 *    weapon, as CTFScatterGun::ApplyPostHitEffects: a hit of more than 30 damage within 400 units
 *    (CanScatterGunKnockBack) pushes the victim away (AirBurstDamageForce x3, capped at 1000,
 *    + 268.33 up) and stuns their movement 0.3 s (forward only); and as CTFScatterGun::FireBullet:
 *    firing in mid-air pushes the shooter back once per time in the air (eye-local x velocity
 *    -300, +50 up) with the same 0.3 s stun. The victim push is server-side in the game too; the
 *    shooter's push is client-predicted in the game, here the server applies it.
 *    Scatterguns are left to the engine.
 *  - Halloween SPELL attributes (pumpkin explosions, green flames, death ghosts, footprints, voices
 *    from below) are read only while TF_IsHolidayActive(kHoliday_HalloweenOrFullMoon)
 *    (tf_gamerules.cpp, shared: server AND client). That function ORs two replicated cvars:
 *    tf_forced_holiday (left as the server has it, e.g. 11 April Fools) and
 *    tf_item_based_forced_holiday. With customslop_spells_holiday 1 the plugin keeps the latter
 *    at kHoliday_FullMoon (8): "Halloween or full moon" becomes true for server and clients while
 *    kHoliday_Halloween (pure Halloween content) and the forced holiday stay as they are. The only
 *    reset of that cvar in the code (Eternaween auto-disable) applies to value 2, not 8. Full moon
 *    also enables the Halloween vision filter on Halloween-only item visuals and Halloween paint
 *    overrides. Tested on 5205: holiday 9 active, 11 still active, 2 inactive, kept across
 *    changelevel. The plugin only writes the cvar when it is 0 or its own 8.
 * Needs (TF2 Classified): tf2classified.smx (TF2_AddCondition/RemoveCondition/StunPlayer,
 * TF2C_GetCondDuration) and tf2attributes_tf2c.smx (TF2Attrib_SetByName).
 */
#include <sourcemod>
#include <sdktools>
#include <sdkhooks>
#include <tf2>
#include <tf2_stocks>
#include <tf2attributes>

#pragma semicolon 1
#pragma newdecls required

#define PLUGIN_VERSION "1.2.0"
#define HOLIDAY_FULLMOON 8                   // kHoliday_FullMoon
#define CFG "configs/customslop/mechanics.cfg"
#define DASH_Z 268.3281572999747
#define SCOUT 1                       // m_iClass
#define KNOCKBACK_MIN_DMG 30.0
#define KNOCKBACK_RANGE_SQ 160000.0   // 400 units
#define COND_DASH view_as<TFCond>(72)        // TF_COND_HALLOWEEN_SPEED_BOOST
#define COND_SPEED view_as<TFCond>(32)       // TF_COND_SPEED_BOOST
#define STUN_FLAGS (TF_STUNFLAG_SLOWDOWN | TF_STUNFLAG_LIMITMOVEMENT)   // TF_STUN_MOVEMENT | _FORWARD_ONLY

static const char g_sSideAttrs[][] = { "halloween reload time decreased", "halloween fire rate bonus", "halloween increased jump height" };

public Plugin myinfo =
{
	name = "CustomSlop mechanics",
	author = "CustomSlop",
	description = "Makes class/weapon-only CustomSlop stats work on the CustomSlop weapons that carry them",
	version = PLUGIN_VERSION,
	url = ""
};

StringMap g_hAirDash;          // "defindex" -> extra air dashes
StringMap g_hKnockback;        // "defindex" -> 1
ConVar g_cvEnabled, g_cvDebug, g_cvSpells;
bool g_bDashCond[MAXPLAYERS + 1];        // we gave this player condition 72
int g_iLastAirDash[MAXPLAYERS + 1];
bool g_bSelfPushed[MAXPLAYERS + 1];
float g_flLastFire[MAXPLAYERS + 1];
int g_iLastKnockTick[MAXPLAYERS + 1][MAXPLAYERS + 1];
int g_iTestTick[MAXPLAYERS + 1];          // sm_customslop_mechanics_testjump: scripted jump input

public void OnPluginStart()
{
	g_hAirDash = new StringMap();
	g_hKnockback = new StringMap();
	g_cvEnabled = CreateConVar("customslop_mechanics_enabled", "1", "Emulate class/weapon-only CustomSlop stats", _, true, 0.0, true, 1.0);
	g_cvDebug = CreateConVar("customslop_mechanics_debug", "0", "Log every emulated mechanic", _, true, 0.0, true, 1.0);
	CreateConVar("customslop_mechanics_version", PLUGIN_VERSION, "CustomSlop mechanics version", FCVAR_NOTIFY | FCVAR_DONTRECORD);
	g_cvSpells = CreateConVar("customslop_spells_holiday", "1", "Keep tf_item_based_forced_holiday at Full Moon (8) so Halloween spell attributes work, whatever tf_forced_holiday is (e.g. April Fools). 0 = put it back to 0.", _, true, 0.0, true, 1.0);
	g_cvSpells.AddChangeHook(OnSpellsChanged);
	CreateTimer(30.0, Timer_Holiday, _, TIMER_REPEAT);
	RegAdminCmd("sm_spelltest", Cmd_SpellTest, ADMFLAG_CHEATS, "sm_spelltest [pumpkin|fire|ghosts|voices|footsteps|all|off] [target] - put Halloween spells on a player's current weapons / player to check them in game (until respawn/resupply)");
	RegAdminCmd("sm_customslop_mechanics_reload", Cmd_Reload, ADMFLAG_CONFIG, "Re-read mechanics.cfg");
	RegAdminCmd("sm_customslop_mechanics_testjump", Cmd_TestJump, ADMFLAG_ROOT, "Test: make a player jump, release, then press jump in mid-air 3 times");
	HookEvent("player_spawn", Event_Reset, EventHookMode_Post);
	HookEvent("player_death", Event_Reset, EventHookMode_Post);
	LoadConfig();
	for (int i = 1; i <= MaxClients; i++)
	{
		if (IsClientInGame(i))
			OnClientPutInServer(i);
	}
}

public void OnPluginEnd()
{
	for (int i = 1; i <= MaxClients; i++)
	{
		if (IsClientInGame(i) && g_bDashCond[i])
			DashCondOff(i);
	}
}

public void OnMapStart()
{
	LoadConfig();
}

public void OnConfigsExecuted()
{
	ApplyHoliday();
}

public void OnSpellsChanged(ConVar cv, const char[] oldValue, const char[] newValue)
{
	ApplyHoliday();
}

public Action Timer_Holiday(Handle timer)
{
	ApplyHoliday();
	return Plugin_Continue;
}

static const char g_sWeaponSpells[][] = { "SPELL: Halloween pumpkin explosions", "SPELL: Halloween green flames", "SPELL: Halloween death ghosts" };

/** Spell attribute on every weapon the player holds (slots 0-2). */
void WeaponSpell(int client, const char[] name, bool on)
{
	for (int slot = 0; slot <= 2; slot++)
	{
		int w = GetPlayerWeaponSlot(client, slot);
		if (w <= MaxClients)
			continue;
		if (on)
			TF2Attrib_SetByName(w, name, 1.0);
		else
			TF2Attrib_RemoveByName(w, name);
	}
}

public Action Cmd_SpellTest(int client, int args)
{
	char what[16], arg[64];
	GetCmdArg(1, what, sizeof(what));
	if (!what[0])
		strcopy(what, sizeof(what), "all");
	int target = client;
	if (args >= 2)
	{
		GetCmdArg(2, arg, sizeof(arg));
		target = FindTarget(client, arg, false, false);
	}
	if (target <= 0 || !IsClientInGame(target) || !IsPlayerAlive(target))
	{
		ReplyToCommand(client, "[CustomSlop] sm_spelltest needs a living player (or a target)");
		return Plugin_Handled;
	}
	bool off = StrEqual(what, "off", false), all = StrEqual(what, "all", false) || off;
	if (all || StrEqual(what, "pumpkin", false))
		WeaponSpell(target, g_sWeaponSpells[0], !off);
	if (all || StrEqual(what, "fire", false))
		WeaponSpell(target, g_sWeaponSpells[1], !off);
	if (all || StrEqual(what, "ghosts", false))
		WeaponSpell(target, g_sWeaponSpells[2], !off);
	if (all || StrEqual(what, "voices", false))
	{
		if (off)
			TF2Attrib_RemoveByName(target, "SPELL: Halloween voice modulation");
		else
			TF2Attrib_SetByName(target, "SPELL: Halloween voice modulation", 1.0);
	}
	if (all || StrEqual(what, "footsteps", false))
	{
		if (off)
			TF2Attrib_RemoveByName(target, "SPELL: set Halloween footstep type");
		else
			TF2Attrib_SetByName(target, "SPELL: set Halloween footstep type", 2.0);    // Headless Horseshoes
	}
	ConVar h = FindConVar("tf_item_based_forced_holiday");
	ReplyToCommand(client, "[CustomSlop] spells %s for %N (tf_item_based_forced_holiday %d; spells need 8 or a Halloween holiday)",
		off ? "removed" : what, target, h != null ? h.IntValue : -1);
	return Plugin_Handled;
}

/** tf_item_based_forced_holiday = Full Moon while spells are wanted; never overrides another value. */
void ApplyHoliday()
{
	ConVar h = FindConVar("tf_item_based_forced_holiday");
	if (h == null)
		return;
	int cur = h.IntValue;
	if (g_cvSpells.BoolValue && cur == 0)
		h.IntValue = HOLIDAY_FULLMOON;
	else if (!g_cvSpells.BoolValue && cur == HOLIDAY_FULLMOON)
		h.IntValue = 0;
}

public void OnClientPutInServer(int client)
{
	g_bDashCond[client] = false;
	g_iLastAirDash[client] = 0;
	g_bSelfPushed[client] = false;
	g_flLastFire[client] = 0.0;
	g_iTestTick[client] = 0;
	for (int i = 0; i <= MaxClients; i++)
		g_iLastKnockTick[i][client] = 0;
	SDKHook(client, SDKHook_OnTakeDamageAlivePost, Hook_DamagePost);
}

public void Event_Reset(Event event, const char[] name, bool dontBroadcast)
{
	int client = GetClientOfUserId(event.GetInt("userid"));
	if (client > 0)
		g_bDashCond[client] = false;           // conditions are cleared on death / respawn
}

public Action Cmd_Reload(int client, int args)
{
	LoadConfig();
	ReplyToCommand(client, "[CustomSlop] mechanics.cfg: %d air dash, %d knockback weapon(s)", g_hAirDash.Size, g_hKnockback.Size);
	return Plugin_Handled;
}

public Action Cmd_TestJump(int client, int args)
{
	char arg[64];
	GetCmdArg(1, arg, sizeof(arg));
	int target = FindTarget(client, arg, false, false);
	if (target > 0)
	{
		g_iTestTick[target] = 1;
		ReplyToCommand(client, "[CustomSlop] scripted jump for %N", target);
	}
	return Plugin_Handled;
}

/** Scripted input for sm_customslop_mechanics_testjump: jump on tick 1-2, release, press in the air on ticks 12, 24, 36. */
public Action OnPlayerRunCmd(int client, int &buttons, int &impulse, float vel[3], float angles[3], int &weapon)
{
	if (g_iTestTick[client] <= 0)
		return Plugin_Continue;
	int t = g_iTestTick[client]++;
	buttons &= ~IN_JUMP;
	if (t <= 2 || (t >= 12 && t <= 13) || (t >= 24 && t <= 25) || (t >= 36 && t <= 37))
		buttons |= IN_JUMP;
	vel[0] = 400.0;                                   // hold forward so the dash has a direction
	if (t > 40)
		g_iTestTick[client] = 0;
	return Plugin_Changed;
}

void LoadConfig()
{
	g_hAirDash.Clear();
	g_hKnockback.Clear();
	char path[PLATFORM_MAX_PATH];
	BuildPath(Path_SM, path, sizeof(path), CFG);
	if (!FileExists(path))
		return;
	KeyValues kv = new KeyValues("customslop_mechanics");
	if (!kv.ImportFromFile(path))
	{
		LogError("could not parse %s", path);
		delete kv;
		return;
	}
	char def[16];
	if (kv.GotoFirstSubKey())
	{
		do
		{
			kv.GetSectionName(def, sizeof(def));
			int dash = kv.GetNum("air_dash", 0);
			if (dash > 0)
				g_hAirDash.SetValue(def, dash);
			if (kv.GetNum("scattergun_knockback", 0) != 0)
				g_hKnockback.SetValue(def, 1);
		}
		while (kv.GotoNextKey());
	}
	delete kv;
}

/** Item definition index of an entity (weapon), or -1. */
int DefIndex(int weapon)
{
	if (weapon <= MaxClients || !IsValidEntity(weapon) || !HasEntProp(weapon, Prop_Send, "m_iItemDefinitionIndex"))
		return -1;
	return GetEntProp(weapon, Prop_Send, "m_iItemDefinitionIndex");
}

bool Lookup(StringMap map, int weapon, int &value)
{
	int def = DefIndex(weapon);
	if (def < 0)
		return false;
	char key[16];
	IntToString(def, key, sizeof(key));
	return map.GetValue(key, value);
}

bool IsScattergun(int weapon)
{
	char cls[64];
	return weapon > MaxClients && IsValidEntity(weapon) && GetEntityClassname(weapon, cls, sizeof(cls))
		&& StrEqual(cls, "tf_weapon_scattergun");
}

int AirDashes(int client)
{
	return HasEntProp(client, Prop_Send, "m_iAirDash") ? GetEntProp(client, Prop_Send, "m_iAirDash") : 0;
}

/** Give condition 72 (engine air dash for any class) without its speed / fire-rate / jump side effects. */
void DashCondOn(int client)
{
	bool hadSpeed = TF2_IsPlayerInCondition(client, COND_SPEED);
	TF2_AddCondition(client, COND_DASH, TFCondDuration_Infinite);
	if (!hadSpeed)
		TF2_RemoveCondition(client, COND_SPEED);
	// ApplyAttributeToPlayer's values can't be removed (RemoveCustomAttribute only drops script-added
	// ones, tested on 5205); overwriting them with the neutral 1.0 works
	for (int i = 0; i < sizeof(g_sSideAttrs); i++)
		TF2Attrib_SetByName(client, g_sSideAttrs[i], 1.0);
	g_bDashCond[client] = true;
}

/** Remove condition 72; a speed boost from elsewhere (removed with it by the engine) is restored. */
void DashCondOff(int client)
{
	g_bDashCond[client] = false;
	if (!TF2_IsPlayerInCondition(client, COND_DASH))
		return;
	float speedLeft = 0.0;
	bool hadSpeed = TF2_IsPlayerInCondition(client, COND_SPEED);
	if (hadSpeed)
		speedLeft = TF2C_GetCondDuration(client, COND_SPEED);
	TF2_RemoveCondition(client, COND_DASH);
	if (hadSpeed && (speedLeft > 0.0 || speedLeft == TFCondDuration_Infinite))
		TF2_AddCondition(client, COND_SPEED, speedLeft);
}

public void OnPlayerRunCmdPost(int client, int buttons, int impulse, const float vel[3], const float angles[3],
	int weapon, int subtype, int cmdnum, int tickcount, int seed, const int mouse[2])
{
	if (!IsPlayerAlive(client))
		return;
	bool onGround = (GetEntityFlags(client) & FL_ONGROUND) != 0;
	if (onGround)
		g_bSelfPushed[client] = false;
	int active = GetEntPropEnt(client, Prop_Send, "m_hActiveWeapon");
	int value;

	// ---- air dash: keep condition 72 exactly while this player may still air dash ----
	bool want = false;
	int dashes = AirDashes(client);
	if (g_cvEnabled.BoolValue && active > MaxClients && GetEntProp(client, Prop_Send, "m_iClass") != SCOUT
		&& Lookup(g_hAirDash, active, value))
		want = dashes < 1 + value;
	if (want != g_bDashCond[client])
	{
		if (want)
			DashCondOn(client);
		else
			DashCondOff(client);
	}
	if (g_cvDebug.BoolValue && dashes != g_iLastAirDash[client])
	{
		float v[3];
		GetEntPropVector(client, Prop_Data, "m_vecAbsVelocity", v);
		LogMessage("air dash %N m_iAirDash %d -> %d, velocity %.0f %.0f %.0f, cond72 %d, speedboost %d, maxspeed %.0f",
			client, g_iLastAirDash[client], dashes, v[0], v[1], v[2], TF2_IsPlayerInCondition(client, COND_DASH),
			TF2_IsPlayerInCondition(client, COND_SPEED), GetEntPropFloat(client, Prop_Send, "m_flMaxspeed"));
	}
	g_iLastAirDash[client] = dashes;

	// ---- scattergun knockback: self push when firing in mid-air (CTFScatterGun::FireBullet) ----
	if (active > MaxClients && HasEntProp(active, Prop_Send, "m_flLastFireTime"))
	{
		float fired = GetEntPropFloat(active, Prop_Send, "m_flLastFireTime");
		bool shot = fired > g_flLastFire[client] && fired > GetGameTime() - 0.1;
		g_flLastFire[client] = fired;
		if (g_cvEnabled.BoolValue && shot && !onGround && !g_bSelfPushed[client] && !IsScattergun(active)
			&& Lookup(g_hKnockback, active, value))
		{
			g_bSelfPushed[client] = true;
			TF2_StunPlayer(client, 0.3, 1.0, STUN_FLAGS);
			float eye[3], fwd[3], v[3];
			GetClientEyeAngles(client, eye);
			GetAngleVectors(eye, fwd, NULL_VECTOR, NULL_VECTOR);
			GetEntPropVector(client, Prop_Data, "m_vecAbsVelocity", v);
			float lx = GetVectorDotProduct(v, fwd);      // eye-local x velocity -> -300
			for (int k = 0; k < 3; k++)
				v[k] += fwd[k] * (-300.0 - lx);
			v[2] += 50.0;
			TeleportEntity(client, NULL_VECTOR, NULL_VECTOR, v);
			if (g_cvDebug.BoolValue)
				LogMessage("knockback self push %N (def %d)", client, DefIndex(active));
		}
	}
}

/** AirBurstDamageForce (tf_weapon_flamethrower.cpp) for a player hull. */
float BurstForce(int client, float damage, float scale)
{
	float mn[3], mx[3];
	GetEntPropVector(client, Prop_Send, "m_vecMins", mn);
	GetEntPropVector(client, Prop_Send, "m_vecMaxs", mx);
	float vol = (mx[0] - mn[0]) * (mx[1] - mn[1]) * (mx[2] - mn[2]);
	if (vol < 1.0)
		vol = 48.0 * 48.0 * 82.0;
	float f = damage * ((48.0 * 48.0 * 82.0) / vol) * scale;
	return f > 1000.0 ? 1000.0 : f;
}

public void Hook_DamagePost(int victim, int attacker, int inflictor, float damage, int damagetype, int weapon,
	const float damageForce[3], const float damagePosition[3], int damagecustom)
{
	if (!g_cvEnabled.BoolValue || attacker < 1 || attacker > MaxClients || attacker == victim
		|| !IsClientInGame(attacker) || !IsClientInGame(victim) || !IsPlayerAlive(victim))
		return;
	int value;
	if (weapon <= MaxClients || IsScattergun(weapon) || !Lookup(g_hKnockback, weapon, value))
		return;
	int tick = GetGameTickCount();
	if (g_iLastKnockTick[attacker][victim] == tick)          // once per shot (pellets share a tick)
		return;
	float a[3], b[3], dir[3];
	GetClientAbsOrigin(attacker, a);
	GetClientAbsOrigin(victim, b);
	SubtractVectors(a, b, dir);
	if (damage <= KNOCKBACK_MIN_DMG || GetVectorLength(dir, true) >= KNOCKBACK_RANGE_SQ)
		return;
	g_iLastKnockTick[attacker][victim] = tick;
	NormalizeVector(dir, dir);
	float force = BurstForce(victim, damage, 3.0);
	float v[3];
	GetEntPropVector(victim, Prop_Data, "m_vecAbsVelocity", v);
	for (int k = 0; k < 3; k++)
		v[k] += -dir[k] * force;
	v[2] += DASH_Z;
	TeleportEntity(victim, NULL_VECTOR, NULL_VECTOR, v);
	TF2_StunPlayer(victim, 0.3, 1.0, STUN_FLAGS, attacker);
	if (g_cvDebug.BoolValue)
		LogMessage("knockback %N -> %N dmg %.0f force %.0f (def %d)", attacker, victim, damage, force, DefIndex(weapon));
}
