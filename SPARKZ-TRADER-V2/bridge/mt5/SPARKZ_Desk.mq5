//+------------------------------------------------------------------+
//| SPARKZ_Desk.mq5 - draws the SPARKZ analysis-desk setup on the     |
//| chart: entry, stop loss, targets, key levels and pattern lines.   |
//|                                                                    |
//| DRAWING ONLY: this program contains no trading function. It never |
//| opens, changes or closes a trade. You place the trade yourself.   |
//+------------------------------------------------------------------+
#property copyright   "C-SPARKZ EMPIRE"
#property version     "1.00"
#property description "Draws the SPARKZ analysis (entry, stop, targets, levels, pattern lines) on this chart."
#property description "Drawing only: it never opens, changes or closes a trade."

input string SparkzServer   = "http://127.0.0.1:8010";  // SPARKZ server (allow it under Tools > Options > Expert Advisors)
input string SparkzToken    = "";                        // empty = read Common\Files\sparkz_desk.txt (INSTALL_MT5_DESK.bat)
input int    RefreshSeconds = 60;                        // how often to update the drawings
input bool   ShowLabels     = true;                      // write the price labels next to the lines

const string PFX = "SPARKZ_";
string g_token = "";

int OnInit()
  {
   g_token = SparkzToken;
   if(g_token == "")
      g_token = ReadToken();
   EventSetTimer(MathMax(15, RefreshSeconds));
   Refresh();
   return(INIT_SUCCEEDED);
  }

void OnDeinit(const int reason)
  {
   EventKillTimer();
   ObjectsDeleteAll(0, PFX);
   Comment("");
  }

void OnTick() { }

void OnTimer() { Refresh(); }

string ReadToken()
  {
   int h = FileOpen("sparkz_desk.txt", FILE_READ | FILE_TXT | FILE_COMMON | FILE_ANSI);
   if(h == INVALID_HANDLE)
      return("");
   string t = FileReadString(h);
   FileClose(h);
   StringTrimLeft(t);
   StringTrimRight(t);
   return(t);
  }

void Refresh()
  {
   string url = SparkzServer + "/api/bridge/desk/" + _Symbol;
   string headers = "X-Bridge-Token: " + g_token + "\r\n";
   char body[], result[];
   string result_headers;
   ResetLastError();
   int code = WebRequest("GET", url, headers, 8000, body, result, result_headers);
   if(code == -1)
     {
      Comment("SPARKZ: add ", SparkzServer, " under Tools > Options > Expert Advisors > Allow WebRequest (error ",
              GetLastError(), "), and make sure SPARKZ is running");
      return;
     }
   if(code == 401 || code == 503)
     {
      Comment("SPARKZ: the token was refused - run INSTALL_MT5_DESK.bat again, then re-attach SPARKZ_Desk");
      return;
     }
   if(code != 200)
     {
      Comment("SPARKZ: the server answered ", code);
      return;
     }
   Draw(CharArrayToString(result, 0, WHOLE_ARRAY, CP_UTF8));
  }

int HexDigit(ushort c)
  {
   if(c >= '0' && c <= '9') return((int)(c - '0'));
   if(c >= 'a' && c <= 'f') return((int)(c - 'a' + 10));
   if(c >= 'A' && c <= 'F') return((int)(c - 'A' + 10));
   return(0);
  }

color HexColor(string h)
  {
   if(StringLen(h) < 6)
      return(clrSilver);
   int r = HexDigit(StringGetCharacter(h, 0)) * 16 + HexDigit(StringGetCharacter(h, 1));
   int g = HexDigit(StringGetCharacter(h, 2)) * 16 + HexDigit(StringGetCharacter(h, 3));
   int b = HexDigit(StringGetCharacter(h, 4)) * 16 + HexDigit(StringGetCharacter(h, 5));
   return((color)((b << 16) | (g << 8) | r));
  }

void Style(string name, color c, ENUM_LINE_STYLE st, string tip)
  {
   ObjectSetInteger(0, name, OBJPROP_COLOR, c);
   ObjectSetInteger(0, name, OBJPROP_STYLE, st);
   ObjectSetInteger(0, name, OBJPROP_WIDTH, 1);
   ObjectSetInteger(0, name, OBJPROP_SELECTABLE, false);
   ObjectSetInteger(0, name, OBJPROP_BACK, true);
   ObjectSetString(0, name, OBJPROP_TOOLTIP, tip);
  }

void Draw(string text)
  {
   ObjectsDeleteAll(0, PFX);
   string lines[];
   int n = StringSplit(text, '\n', lines);
   long offset = (long)(TimeTradeServer() - TimeGMT());      // SPARKZ sends UTC; the chart uses server time
   datetime label_time = iTime(_Symbol, _Period, 0) + PeriodSeconds() * 2;
   string status = "";
   for(int i = 0; i < n; i++)
     {
      string f[];
      int k = StringSplit(lines[i], '|', f);
      if(k < 2)
         continue;
      if(f[0] == "STATUS")
        {
         status = f[1];
         continue;
        }
      if(k < 9)
         continue;
      string name = PFX + f[1];
      color c = HexColor(f[6]);
      ENUM_LINE_STYLE st = STYLE_SOLID;
      if(f[7] == "dash") st = STYLE_DASH;
      if(f[7] == "dot")  st = STYLE_DOT;
      if(f[0] == "HLINE")
        {
         double p = StringToDouble(f[3]);
         if(ObjectCreate(0, name, OBJ_HLINE, 0, 0, p))
            Style(name, c, st, f[8]);
         if(ShowLabels && ObjectCreate(0, name + "_t", OBJ_TEXT, 0, label_time, p))
           {
            ObjectSetString(0, name + "_t", OBJPROP_TEXT, f[8]);
            ObjectSetInteger(0, name + "_t", OBJPROP_COLOR, c);
            ObjectSetInteger(0, name + "_t", OBJPROP_FONTSIZE, 8);
            ObjectSetInteger(0, name + "_t", OBJPROP_ANCHOR, ANCHOR_LEFT_LOWER);
            ObjectSetInteger(0, name + "_t", OBJPROP_SELECTABLE, false);
           }
        }
      else if(f[0] == "TREND")
        {
         datetime t1 = (datetime)(StringToInteger(f[2]) + offset);
         datetime t2 = (datetime)(StringToInteger(f[4]) + offset);
         if(ObjectCreate(0, name, OBJ_TREND, 0, t1, StringToDouble(f[3]), t2, StringToDouble(f[5])))
           {
            Style(name, c, st, f[8]);
            ObjectSetInteger(0, name, OBJPROP_RAY_RIGHT, false);
            ObjectSetInteger(0, name, OBJPROP_WIDTH, 2);
           }
        }
     }
   Comment(status, "\nSPARKZ draws only - you place the trade. Updated ", TimeToString(TimeLocal(), TIME_MINUTES));
   ChartRedraw(0);
  }
//+------------------------------------------------------------------+
