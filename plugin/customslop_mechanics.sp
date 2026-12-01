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
 * Mechanics (behaviour copied from the TF2 SDK, src/game/shared/tf):
 *  - air_dash N ("Grants Triple Jump while deployed", attribute class air_dash_count): the engine
 *    only reads it for Scouts (tf_gamemovement.cpp CheckJumpButton / AirDash). For every other
 *    class, while the weapon is ACTIVE, jump in mid-air = an air dash: velocity = the view-relative
 *    movement input (forwardmove/sidemove) plus 268.33 u/s up (CTFGameMovement::AirDash). A
 *    Scout's base air dash + N extra -> other classes get 1 + N air jumps, so the text stays true.
 *    Scouts are left to the engine.
 *  - scattergun_knockback ("Deals knockback to victims and yourself", set_scattergun_has_knockback):
 *    the engine only reads it on scatterguns (tf_weapon_shotgun.cpp CTFScatterGun). On any other
 *    weapon: a hit of more than 30 damage within 400 units pushes the victim away
 *    (AirBurstDamageForce x3, capped at 1000, plus 268.33 up); firing it in mid-air pushes the
 *    shooter back once per time in the air (local x velocity -300, +50 up). Scatterguns are left
 *    to the engine.
 * Movement is applied server-side, so the user's own client sees a small prediction correction.
 */
#include <sourcemod>
#include <sdktools>
#include <sdkhooks>

#pragma semicolon 1
#pragma newdecls required

#define PLUGIN_VERSION "1.0.0"
#define CFG "configs/customslop/mechanics.cfg"
#define DASH_Z 268.3281572999747
#define SCOUT 1                       // m_iClass
#define KNOCKBACK_MIN_DMG 30.0
#define KNOCKBACK_RANGE_SQ 160000.0   // 400 units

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
ConVar g_cvEnabled, g_cvDebug;
int g_iDashes[MAXPLAYERS + 1];
bool g_bSelfPushed[MAXPLAYERS + 1];
int g_iLastButtons[MAXPLAYERS + 1];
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
	RegAdminCmd("sm_customslop_mechanics_reload", Cmd_Reload, ADMFLAG_CONFIG, "Re-read mechanics.cfg");
	RegAdminCmd("sm_customslop_mechanics_testjump", Cmd_TestJump, ADMFLAG_ROOT, "Test: make a player jump, release, then press jump in mid-air 3 times");
	LoadConfig();
	for (int i = 1; i <= MaxClients; i++)
	{
		if (IsClientInGame(i))
			OnClientPutInServer(i);
	}
}

public void OnMapStart()
{
	LoadConfig();
}

public void OnClientPutInServer(int client)
{
	g_iDashes[client] = 0;
	g_bSelfPushed[client] = false;
	g_iLastButtons[client] = 0;
	g_flLastFire[client] = 0.0;
	g_iTestTick[client] = 0;
	for (int i = 0; i <= MaxClients; i++)
		g_iLastKnockTick[i][client] = 0;
	SDKHook(client, SDKHook_OnTakeDamageAlivePost, Hook_DamagePost);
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

public void OnPlayerRunCmdPost(int client, int buttons, int impulse, const float vel[3], const float angles[3],
	int weapon, int subtype, int cmdnum, int tickcount, int seed, const int mouse[2])
{
	int last = g_iLastButtons[client];
	g_iLastButtons[client] = buttons;
	if (!g_cvEnabled.BoolValue || !IsPlayerAlive(client))
		return;
	bool onGround = (GetEntityFlags(client) & FL_ONGROUND) != 0;
	if (onGround)
	{
		g_iDashes[client] = 0;
		g_bSelfPushed[client] = false;
	}
	int active = GetEntPropEnt(client, Prop_Send, "m_hActiveWeapon");
	if (active <= MaxClients)
		return;
	int value;

	// ---- air dash (non-Scouts; the engine does Scouts) ----
	if ((buttons & IN_JUMP) && !(last & IN_JUMP) && !onGround
		&& GetEntProp(client, Prop_Send, "m_iClass") != SCOUT
		&& GetEntProp(client, Prop_Data, "m_nWaterLevel") < 2
		&& GetEntityMoveType(client) == MOVETYPE_WALK
		&& Lookup(g_hAirDash, active, value) && g_iDashes[client] < 1 + value)
	{
		g_iDashes[client]++;
		float fwd[3], right[3], ang[3], v[3];
		ang[1] = angles[1];
		GetAngleVectors(ang, fwd, right, NULL_VECTOR);
		fwd[2] = 0.0;
		right[2] = 0.0;
		NormalizeVector(fwd, fwd);
		NormalizeVector(right, right);
		v[0] = fwd[0] * vel[0] + right[0] * vel[1];
		v[1] = fwd[1] * vel[0] + right[1] * vel[1];
		v[2] = DASH_Z;
		TeleportEntity(client, NULL_VECTOR, NULL_VECTOR, v);
		if (g_cvDebug.BoolValue)
			LogMessage("air dash %N #%d/%d (def %d)", client, g_iDashes[client], 1 + value, DefIndex(active));
	}

	// ---- scattergun knockback: self push when firing in mid-air ----
	if (HasEntProp(active, Prop_Send, "m_flLastFireTime"))
	{
		float fired = GetEntPropFloat(active, Prop_Send, "m_flLastFireTime");
		bool shot = fired > g_flLastFire[client] && fired > GetGameTime() - 0.1;
		g_flLastFire[client] = fired;
		if (shot && !onGround && !g_bSelfPushed[client] && !IsScattergun(active) && Lookup(g_hKnockback, active, value))
		{
			g_bSelfPushed[client] = true;
			float eye[3], fwd[3], right[3], up[3], v[3];
			GetClientEyeAngles(client, eye);
			GetAngleVectors(eye, fwd, right, up);
			GetEntPropVector(client, Prop_Data, "m_vecAbsVelocity", v);
			// local frame of the eye angles: replace the forward component with -300, keep the rest
			float lx = GetVectorDotProduct(v, fwd);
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
	if (g_cvDebug.BoolValue)
		LogMessage("knockback %N -> %N dmg %.0f force %.0f (def %d)", attacker, victim, damage, force, DefIndex(weapon));
}
